/* The video engine's decoder (VIDEO_ENGINE_PLAN.md): a video file's frames,
 * exact, decoded ahead on a thread of its own and handed out as BGRA at the
 * size asked for. Subtitld reaches it through ctypes
 * (src/subtitld/modules/video_engine/library.py).
 *
 * A frame is asked for by time (microseconds, as FFmpeg gives the stream's
 * timestamps): the frame shown at that time is the last one whose timestamp
 * is not after it. Ask for the middle of a frame, (n + 0.5) / rate, and
 * rounding never picks its neighbour.
 *
 *   SvDecoder *sv_open(path, threads, error, error_size)
 *   SvDecoder *sv_open_with(path, threads, decoder_name, colors, error, error_size)
 *                  decoder_name: FFmpeg's decoder to use for the picture
 *                  (libvpx-vp9 reads a WebM's transparency), NULL for its own;
 *                  colors: SV_COLORS_PREVIEW or SV_COLORS_FFMPEG (below)
 *   void       sv_info(decoder, &info)
 *   int        sv_set_output(decoder, width, height, scaler, ahead, behind)
 *   int        sv_frame_at(decoder, time_us, out, stride, wait_ms, &pts_us)
 *                  1: the frame is in `out` (not copied when out is NULL),
 *                  0: not decoded yet (it is being; ask again), < 0: failed
 *   void       sv_stats(decoder, int64_t[4])   seeks, decoded, converted, retries
 *   void       sv_close(decoder)
 *   void       sv_set_log_level(level)         FFmpeg's own messages (AV_LOG_*)
 *   void       sv_blend(...)                   a premultiplied BGRA picture over another
 *   void       sv_blend_scaled(...)            the same, stretched into a rectangle
 *
 * Frames come as BGRA, premultiplied where the file's picture is
 * see-through (opaque otherwise, the fourth byte 255).
 *
 * Frames are kept from `behind` before the time last asked for to `ahead`
 * after it, so playing on and stepping back are both served from memory;
 * older ones are let go as new ones come.
 * A time outside that is reached by decoding on (no frame converted on the
 * way) when no keyframe lies between, else by seeking to the keyframe
 * before it.
 *
 * Only FFmpeg's stable calls, so the same source builds against FFmpeg 6,
 * 7 and 8. POSIX threads: Windows needs a few lines more.
 */
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/display.h>
#include <libavutil/imgutils.h>
#include <libavutil/opt.h>
#include <libavutil/pixdesc.h>
#include <libswscale/swscale.h>

#define SV_API __attribute__((visibility("default")))
#define NONE INT64_MIN

typedef struct SvInfo {
    int32_t width, height;
    int32_t rate_num, rate_den;
    int64_t duration_us, start_us, frames;
    int32_t rotation, bits;
    char codec[32], pix_fmt[32];
    /* Where the file's time starts (the earliest stream's first timestamp):
     * the player's 0. And the shape of a pixel, 1:1 unless the file says. */
    int64_t file_start_us;
    int32_t sar_num, sar_den;
    /* Whether its picture is see-through somewhere (by its pixel format,
     * or a Matroska alpha_mode tag). */
    int32_t alpha;
} SvInfo;

/* How an untagged picture's colours are read: as the preview reads the
 * video's (BT.709 above 576 lines, BT.601 up to them), or as the `ffmpeg`
 * program does (BT.601), which is how a Video element's render is made. */
enum { SV_COLORS_PREVIEW = 0, SV_COLORS_FFMPEG = 1 };

typedef struct Slot {
    int64_t pts;
    AVFrame *image;
} Slot;

typedef struct SvDecoder {
    AVFormatContext *format;
    AVCodecContext *codec;
    AVStream *stream;
    AVPacket *packet;
    int index, draining, sws_threads, colors;
    int64_t start_us, frame_us;

    struct SwsContext *sws;
    int sws_key[8];
    AVBufferPool *pool;
    int pool_size;

    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t wake, came;

    /* Under the lock. */
    Slot *slots;
    int count, capacity;
    int out_w, out_h, scaler, ahead, behind;
    int64_t wanted, first_pts;
    int ask, resized, stop, eof, failed, started;
    int64_t stats[4];

    /* The decoding thread's own. */
    AVFrame **ring;
    int ring_count, ring_size;
    int skipping, after_seek, seek_at_start;
    int64_t pos, seek_goal, lo_hint, retry_back;
} SvDecoder;

/* ------------------------------------------------------------- helpers */
static int64_t clamp_time(SvDecoder *d, int64_t t)
{
    return d->first_pts != NONE && t < d->first_pts ? d->first_pts : t;
}

/* The slot showing at `t`, or -1: the last one only once the file has ended
 * (until the next frame comes, where it ends is not known). */
static int find_slot(SvDecoder *d, int64_t t)
{
    int i;
    if (!d->count || t < d->slots[0].pts)
        return -1;
    i = d->count - 1;
    while (d->slots[i].pts > t)
        i--;
    if (i < d->count - 1 || d->eof)
        return i;
    return -1;
}

static int ahead_count(SvDecoder *d)
{
    int i = d->count, n = 0;
    while (i > 0 && d->slots[i - 1].pts > d->wanted) {
        i--;
        n++;
    }
    return n;
}

static void clear_slots(SvDecoder *d)
{
    for (int i = 0; i < d->count; i++)
        av_frame_free(&d->slots[i].image);
    d->count = 0;
}

static void clear_ring(SvDecoder *d)
{
    for (int i = 0; i < d->ring_count; i++)
        av_frame_free(&d->ring[i]);
    d->ring_count = 0;
}

/* Frames more than `behind` before the one asked for are let go. */
static void trim_slots(SvDecoder *d)
{
    int64_t t = clamp_time(d, d->wanted);
    int at = -1, drop;

    for (int i = d->count - 1; i >= 0; i--)
        if (d->slots[i].pts <= t) {
            at = i;
            break;
        }
    drop = at - d->behind;
    if (drop <= 0)
        return;
    for (int i = 0; i < drop; i++)
        av_frame_free(&d->slots[i].image);
    memmove(d->slots, d->slots + drop, sizeof(Slot) * (d->count - drop));
    d->count -= drop;
}

static void push_slot(SvDecoder *d, int64_t pts, AVFrame *image)
{
    if (!image)
        return;
    trim_slots(d);
    if (d->count == d->capacity) {
        av_frame_free(&d->slots[0].image);
        memmove(d->slots, d->slots + 1, sizeof(Slot) * (d->count - 1));
        d->count--;
    }
    d->slots[d->count].pts = pts;
    d->slots[d->count].image = image;
    d->count++;
}

static int64_t frame_time(SvDecoder *d, const AVFrame *frame)
{
    int64_t ts = frame->best_effort_timestamp;
    if (ts == AV_NOPTS_VALUE)
        ts = frame->pts;
    if (ts == AV_NOPTS_VALUE)
        return d->pos != NONE ? d->pos + d->frame_us : d->start_us;
    return av_rescale_q(ts, d->stream->time_base, AV_TIME_BASE_Q);
}

/* The time of the keyframe a seek to `t` lands on, NONE where the file's
 * index does not say. */
static int64_t keyframe_before(SvDecoder *d, int64_t t)
{
    int64_t ts = av_rescale_q_rnd(t, AV_TIME_BASE_Q, d->stream->time_base, AV_ROUND_DOWN);
    int i = av_index_search_timestamp(d->stream, ts, AVSEEK_FLAG_BACKWARD);
    const AVIndexEntry *entry = i >= 0 ? avformat_index_get_entry(d->stream, i) : NULL;
    if (!entry)
        return NONE;
    return av_rescale_q(entry->timestamp, d->stream->time_base, AV_TIME_BASE_Q);
}

/* ---------------------------------------------------------- converting */
/* As modules.video_layers.colors_from reads a picture's colours: by its
 * tags, and untagged BT.709 above 576 lines, BT.601 up to them. */
static int matrix_of(const SvDecoder *d, const AVFrame *frame)
{
    switch (frame->colorspace) {
    case AVCOL_SPC_BT709:
        return SWS_CS_ITU709;
    case AVCOL_SPC_BT470BG:
    case AVCOL_SPC_SMPTE170M:
        return SWS_CS_ITU601;
    case AVCOL_SPC_BT2020_NCL:
    case AVCOL_SPC_BT2020_CL:
        return SWS_CS_BT2020;
    default:
        if (d->colors == SV_COLORS_FFMPEG)
            return SWS_CS_ITU601;
        return frame->height > 576 ? SWS_CS_ITU709 : SWS_CS_ITU601;
    }
}

/* A picture kept as red, green and blue (or a palette of them) has no
 * matrix or range to be read by. */
static int is_rgb(int format)
{
    const AVPixFmtDescriptor *desc = av_pix_fmt_desc_get(format);
    return desc && (desc->flags & (AV_PIX_FMT_FLAG_RGB | AV_PIX_FMT_FLAG_PAL));
}

static int has_alpha(int format)
{
    const AVPixFmtDescriptor *desc = av_pix_fmt_desc_get(format);
    return desc && (desc->flags & AV_PIX_FMT_FLAG_ALPHA);
}

/* Straight BGRA to premultiplied, in place. */
static void premultiply(AVFrame *image)
{
    for (int y = 0; y < image->height; y++) {
        uint8_t *p = image->data[0] + (size_t)y * image->linesize[0];
        for (int x = 0; x < image->width; x++, p += 4) {
            unsigned a = p[3];
            if (a == 255)
                continue;
            for (int c = 0; c < 3; c++) {
                unsigned v = p[c] * a + 128;
                p[c] = (uint8_t)((v + (v >> 8)) >> 8);
            }
        }
    }
}

static int full_range(const AVFrame *frame)
{
    if (frame->color_range == AVCOL_RANGE_JPEG)
        return 1;
    return frame->format == AV_PIX_FMT_YUVJ420P || frame->format == AV_PIX_FMT_YUVJ422P
        || frame->format == AV_PIX_FMT_YUVJ444P;
}

static AVFrame *convert(SvDecoder *d, const AVFrame *frame, int w, int h, int scaler)
{
    int key[8] = {frame->width, frame->height, frame->format, matrix_of(d, frame), full_range(frame), w, h, scaler};
    int stride = FFALIGN(w * 4, 64), size = stride * h + 64;
    AVFrame *out;

    if (!d->sws || memcmp(key, d->sws_key, sizeof(key))) {
        static const int flags[] = {SWS_FAST_BILINEAR, SWS_BILINEAR, SWS_BICUBIC, SWS_AREA};
        sws_freeContext(d->sws);
        d->sws = sws_alloc_context();
        if (!d->sws)
            return NULL;
        av_opt_set_int(d->sws, "srcw", frame->width, 0);
        av_opt_set_int(d->sws, "srch", frame->height, 0);
        av_opt_set_int(d->sws, "src_format", frame->format, 0);
        av_opt_set_int(d->sws, "dstw", w, 0);
        av_opt_set_int(d->sws, "dsth", h, 0);
        av_opt_set_int(d->sws, "dst_format", AV_PIX_FMT_BGRA, 0);
        av_opt_set_int(d->sws, "sws_flags", flags[scaler < 0 || scaler > 3 ? 1 : scaler], 0);
        av_opt_set_int(d->sws, "threads", d->sws_threads, 0);
        if (sws_init_context(d->sws, NULL, NULL) < 0) {
            sws_freeContext(d->sws);
            d->sws = NULL;
            return NULL;
        }
        if (!is_rgb(frame->format))
            sws_setColorspaceDetails(d->sws, sws_getCoefficients(key[3]), key[4],
                                     sws_getCoefficients(SWS_CS_ITU709), 1, 0, 1 << 16, 1 << 16);
        memcpy(d->sws_key, key, sizeof(key));
    }
    if (!d->pool || d->pool_size != size) {
        av_buffer_pool_uninit(&d->pool);
        d->pool = av_buffer_pool_init(size, NULL);
        d->pool_size = size;
    }
    out = av_frame_alloc();
    if (!out || !d->pool)
        goto fail;
    out->buf[0] = av_buffer_pool_get(d->pool);
    if (!out->buf[0])
        goto fail;
    out->format = AV_PIX_FMT_BGRA;
    out->width = w;
    out->height = h;
    out->data[0] = out->buf[0]->data;
    out->linesize[0] = stride;
    if (sws_scale_frame(d->sws, out, frame) < 0)
        goto fail;
    if (has_alpha(frame->format))
        premultiply(out);
    return out;
fail:
    av_frame_free(&out);
    return NULL;
}

/* ------------------------------------------------------------ decoding */
static int next_frame(SvDecoder *d, AVFrame *frame)
{
    int errors = 0;
    for (;;) {
        int ret = avcodec_receive_frame(d->codec, frame);
        if (ret == 0 || ret == AVERROR_EOF)
            return ret;
        if (ret != AVERROR(EAGAIN)) {
            if (++errors > 64)
                return ret;
            continue;
        }
        ret = av_read_frame(d->format, d->packet);
        if (ret < 0) {
            if (d->draining)
                return AVERROR_EOF;
            d->draining = 1;
            avcodec_send_packet(d->codec, NULL);
            continue;
        }
        if (d->packet->stream_index == d->index)
            avcodec_send_packet(d->codec, d->packet);
        av_packet_unref(d->packet);
    }
}

/* To the keyframe at or before `limit`, on the way to `goal`. */
static void do_seek(SvDecoder *d, int64_t goal, int64_t limit)
{
    int64_t ts;
    d->seek_at_start = limit <= d->start_us;
    if (d->seek_at_start)
        limit = d->start_us;
    ts = av_rescale_q_rnd(limit, AV_TIME_BASE_Q, d->stream->time_base, AV_ROUND_DOWN);
    if (avformat_seek_file(d->format, d->index, INT64_MIN, ts, ts, 0) < 0
        && av_seek_frame(d->format, d->index, ts, AVSEEK_FLAG_BACKWARD) < 0)
        av_seek_frame(d->format, -1, 0, AVSEEK_FLAG_BACKWARD);
    avcodec_flush_buffers(d->codec);
    d->draining = 0;
    d->pos = NONE;
    d->after_seek = 1;
    d->skipping = 1;
    d->seek_goal = goal;
    d->lo_hint = limit;
}

enum { DO_NOTHING, DO_SEEK };

/* What the time now asked for takes: called with the lock held. */
static int decide(SvDecoder *d)
{
    int64_t t = clamp_time(d, d->wanted), lo, ref, keyframe;

    if (d->resized) {
        d->resized = 0;
        clear_slots(d);
        if (d->started && !d->skipping)
            return DO_SEEK;
    }
    if (find_slot(d, t) >= 0 || d->failed)
        return DO_NOTHING;
    if (!d->started) {
        d->started = 1;
        return DO_SEEK;
    }
    lo = d->count ? d->slots[0].pts : d->ring_count ? frame_time(d, d->ring[0]) : d->lo_hint;
    if (t < lo)
        return d->seek_at_start && d->pos == NONE ? DO_NOTHING : DO_SEEK;
    if (!d->skipping && !d->count)
        return DO_SEEK;
    ref = d->pos != NONE && d->pos > d->seek_goal ? d->pos : d->seek_goal;
    keyframe = keyframe_before(d, t);
    if (keyframe != NONE ? keyframe > ref : t > ref + 1000000)
        return DO_SEEK;
    if (!d->eof && !d->skipping && d->pos != NONE && t > d->pos + d->ahead * d->frame_us) {
        /* Further on than is decoded ahead, with no keyframe between:
         * decoded on to it, nothing converted on the way. */
        clear_slots(d);
        d->skipping = 1;
        d->lo_hint = d->pos + 1;
    }
    return DO_NOTHING;
}

/* The frames held back while skipping, and `last` (or none, at the file's
 * end), converted and kept. Called with the lock held; converts without it. */
static void finish_skip(SvDecoder *d, AVFrame *last, int64_t last_pts)
{
    int n = d->ring_count, w = d->out_w, h = d->out_h, scaler = d->scaler;
    AVFrame *images[66];
    int64_t times[66];

    pthread_mutex_unlock(&d->lock);
    for (int i = 0; i < n; i++) {
        times[i] = frame_time(d, d->ring[i]);
        images[i] = convert(d, d->ring[i], w, h, scaler);
    }
    if (last) {
        times[n] = last_pts;
        images[n] = convert(d, last, w, h, scaler);
    }
    pthread_mutex_lock(&d->lock);
    for (int i = 0; i < n + (last ? 1 : 0); i++) {
        push_slot(d, times[i], images[i]);
        d->stats[2]++;
    }
    clear_ring(d);
    d->skipping = 0;
}

static void *run(void *arg)
{
    SvDecoder *d = arg;
    AVFrame *frame = av_frame_alloc();
    int ret;

    pthread_mutex_lock(&d->lock);
    while (!d->stop) {
        if (d->ask) {
            d->ask = 0;
            if (decide(d) == DO_SEEK) {
                int64_t goal = clamp_time(d, d->wanted);
                clear_slots(d);
                clear_ring(d);
                d->eof = 0;
                d->retry_back = 0;
                d->stats[0]++;
                pthread_mutex_unlock(&d->lock);
                do_seek(d, goal, goal);
                pthread_mutex_lock(&d->lock);
            }
            continue;
        }
        if (!d->started || d->failed || d->eof || (!d->skipping && ahead_count(d) >= d->ahead)) {
            pthread_cond_wait(&d->wake, &d->lock);
            continue;
        }
        pthread_mutex_unlock(&d->lock);
        ret = next_frame(d, frame);
        pthread_mutex_lock(&d->lock);
        if (ret == AVERROR_EOF) {
            if (d->skipping)
                finish_skip(d, NULL, 0);
            d->eof = 1;
            pthread_cond_broadcast(&d->came);
            continue;
        }
        if (ret < 0) {
            d->failed = 1;
            pthread_cond_broadcast(&d->came);
            continue;
        }
        d->stats[1]++;
        int64_t pts = frame_time(d, frame), goal = clamp_time(d, d->wanted);
        if (d->after_seek) {
            d->after_seek = 0;
            if (d->seek_at_start) {
                d->first_pts = pts;
                goal = clamp_time(d, d->wanted);
            } else if (pts > goal) {
                /* The keyframe landed on shows after the frame asked for
                 * (frames that come before it in the picture's order follow
                 * it in the file's): from further back. */
                d->retry_back = d->retry_back ? d->retry_back * 2 : 1000000;
                d->stats[3]++;
                av_frame_unref(frame);
                pthread_mutex_unlock(&d->lock);
                do_seek(d, goal, goal - d->retry_back);
                pthread_mutex_lock(&d->lock);
                continue;
            }
        }
        d->pos = pts;
        if (d->skipping) {
            if (pts > goal) {
                finish_skip(d, frame, pts);
                pthread_cond_broadcast(&d->came);
            } else {
                if (d->ring_count == d->ring_size) {
                    av_frame_free(&d->ring[0]);
                    memmove(d->ring, d->ring + 1, sizeof(AVFrame *) * (d->ring_count - 1));
                    d->ring_count--;
                }
                d->ring[d->ring_count] = av_frame_alloc();
                av_frame_move_ref(d->ring[d->ring_count++], frame);
            }
        } else {
            int w = d->out_w, h = d->out_h, scaler = d->scaler;
            AVFrame *image;
            pthread_mutex_unlock(&d->lock);
            image = convert(d, frame, w, h, scaler);
            pthread_mutex_lock(&d->lock);
            push_slot(d, pts, image);
            d->stats[2]++;
            pthread_cond_broadcast(&d->came);
        }
        av_frame_unref(frame);
    }
    pthread_mutex_unlock(&d->lock);
    av_frame_free(&frame);
    return NULL;
}

/* ----------------------------------------------------------------- API */
SV_API const char *sv_version(void)
{
    return "c " LIBAVCODEC_IDENT;
}

SV_API void sv_close(SvDecoder *d)
{
    if (!d)
        return;
    if (d->slots) {
        pthread_mutex_lock(&d->lock);
        d->stop = 1;
        pthread_cond_broadcast(&d->wake);
        pthread_mutex_unlock(&d->lock);
        pthread_join(d->thread, NULL);
        clear_slots(d);
        clear_ring(d);
        pthread_mutex_destroy(&d->lock);
        pthread_cond_destroy(&d->wake);
        pthread_cond_destroy(&d->came);
    }
    free(d->slots);
    free(d->ring);
    sws_freeContext(d->sws);
    av_buffer_pool_uninit(&d->pool);
    av_packet_free(&d->packet);
    avcodec_free_context(&d->codec);
    avformat_close_input(&d->format);
    free(d);
}

SV_API SvDecoder *sv_open_with(const char *path, int threads, const char *decoder_name, int colors, char *error,
                               int error_size)
{
    SvDecoder *d = calloc(1, sizeof(*d));
    const AVCodec *codec = NULL;
    AVRational rate;
    int ret;

    if (!d)
        return NULL;
    d->colors = colors;
    ret = avformat_open_input(&d->format, path, NULL, NULL);
    if (ret >= 0)
        ret = avformat_find_stream_info(d->format, NULL);
    if (ret >= 0)
        ret = d->index = av_find_best_stream(d->format, AVMEDIA_TYPE_VIDEO, -1, -1, &codec, 0);
    if (ret >= 0 && decoder_name && *decoder_name) {
        /* The decoder asked for by name, when it is one for this picture. */
        const AVCodec *named = avcodec_find_decoder_by_name(decoder_name);
        if (!named || named->id != d->format->streams[d->index]->codecpar->codec_id) {
            if (error && error_size > 0)
                snprintf(error, error_size, "no decoder %s", decoder_name);
            sv_close(d);
            return NULL;
        }
        codec = named;
    }
    if (ret >= 0) {
        d->stream = d->format->streams[d->index];
        d->codec = avcodec_alloc_context3(codec);
        ret = d->codec ? avcodec_parameters_to_context(d->codec, d->stream->codecpar) : AVERROR(ENOMEM);
    }
    if (ret >= 0) {
        d->codec->thread_count = threads;
        d->codec->thread_type = FF_THREAD_FRAME | FF_THREAD_SLICE;
        d->codec->pkt_timebase = d->stream->time_base;
        ret = avcodec_open2(d->codec, codec, NULL);
    }
    if (ret < 0) {
        /* A file with no picture is told apart from one that cannot be read. */
        if (error && error_size > 0 && ret == AVERROR_STREAM_NOT_FOUND)
            snprintf(error, error_size, "no video stream");
        else if (error && error_size > 0)
            av_strerror(ret, error, error_size);
        sv_close(d);
        return NULL;
    }
    for (unsigned i = 0; i < d->format->nb_streams; i++)
        if ((int)i != d->index)
            d->format->streams[i]->discard = AVDISCARD_ALL;
    rate = d->stream->avg_frame_rate.num ? d->stream->avg_frame_rate : d->stream->r_frame_rate;
    d->frame_us = rate.num ? av_rescale(1000000, rate.den, rate.num) : 40000;
    d->start_us = d->stream->start_time != AV_NOPTS_VALUE
        ? av_rescale_q(d->stream->start_time, d->stream->time_base, AV_TIME_BASE_Q) : 0;
    d->sws_threads = threads > 0 ? (threads > 4 ? 4 : threads) : 4;
    d->packet = av_packet_alloc();
    d->out_w = d->codec->width;
    d->out_h = d->codec->height;
    d->scaler = 1;
    d->ahead = 12;
    d->behind = 8;
    d->capacity = 64 + 64 + 4;
    d->ring_size = d->behind + 1;
    d->slots = calloc(d->capacity, sizeof(Slot));
    d->ring = calloc(65, sizeof(AVFrame *));
    d->first_pts = d->pos = d->seek_goal = d->lo_hint = NONE;
    pthread_mutex_init(&d->lock, NULL);
    pthread_cond_init(&d->wake, NULL);
    pthread_cond_init(&d->came, NULL);
    pthread_create(&d->thread, NULL, run, d);
    return d;
}

SV_API SvDecoder *sv_open(const char *path, int threads, char *error, int error_size)
{
    return sv_open_with(path, threads, NULL, SV_COLORS_PREVIEW, error, error_size);
}

SV_API void sv_info(SvDecoder *d, SvInfo *info)
{
    AVRational rate = d->stream->avg_frame_rate.num ? d->stream->avg_frame_rate : d->stream->r_frame_rate;
    const AVPixFmtDescriptor *desc = av_pix_fmt_desc_get(d->codec->pix_fmt);
    const int32_t *matrix = NULL;

    memset(info, 0, sizeof(*info));
    info->width = d->codec->width;
    info->height = d->codec->height;
    info->rate_num = rate.num;
    info->rate_den = rate.den;
    info->duration_us = d->format->duration != AV_NOPTS_VALUE ? d->format->duration : 0;
    info->start_us = d->start_us;
    info->frames = d->stream->nb_frames;
    info->bits = desc ? desc->comp[0].depth : 8;
#if LIBAVCODEC_VERSION_INT >= AV_VERSION_INT(60, 31, 102)
    const AVPacketSideData *side = av_packet_side_data_get(d->stream->codecpar->coded_side_data,
                                                           d->stream->codecpar->nb_coded_side_data,
                                                           AV_PKT_DATA_DISPLAYMATRIX);
    matrix = side ? (const int32_t *)side->data : NULL;
#else
    matrix = (const int32_t *)av_stream_get_side_data(d->stream, AV_PKT_DATA_DISPLAYMATRIX, NULL);
#endif
    if (matrix)
        info->rotation = (int)(-av_display_rotation_get(matrix));
    info->file_start_us = d->format->start_time != AV_NOPTS_VALUE ? d->format->start_time : 0;
    {
        AVRational sar = av_guess_sample_aspect_ratio(d->format, d->stream, NULL);
        info->sar_num = sar.num > 0 && sar.den > 0 ? sar.num : 1;
        info->sar_den = sar.num > 0 && sar.den > 0 ? sar.den : 1;
    }
    {
        const AVDictionaryEntry *tag = av_dict_get(d->stream->metadata, "alpha_mode", NULL, 0);
        info->alpha = has_alpha(d->codec->pix_fmt) || (tag && tag->value && tag->value[0] == '1');
    }
    snprintf(info->codec, sizeof(info->codec), "%s", avcodec_get_name(d->codec->codec_id));
    snprintf(info->pix_fmt, sizeof(info->pix_fmt), "%s", desc ? desc->name : "?");
}

SV_API int sv_set_output(SvDecoder *d, int width, int height, int scaler, int ahead, int behind)
{
    if (width < 2 || height < 2 || ahead < 1 || ahead > 64 || behind < 0 || behind > 64)
        return -1;
    pthread_mutex_lock(&d->lock);
    if (width != d->out_w || height != d->out_h || scaler != d->scaler) {
        d->out_w = width;
        d->out_h = height;
        d->scaler = scaler;
        d->resized = 1;
        d->ask = 1;
    }
    d->ahead = ahead;
    d->behind = behind;
    d->ring_size = behind + 1;
    pthread_cond_broadcast(&d->wake);
    pthread_mutex_unlock(&d->lock);
    return 0;
}

SV_API int sv_frame_at(SvDecoder *d, int64_t time_us, uint8_t *out, int stride, int wait_ms, int64_t *pts_us)
{
    struct timespec until;
    int result = 0;

    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_sec += wait_ms / 1000;
    until.tv_nsec += (long)(wait_ms % 1000) * 1000000L;
    if (until.tv_nsec >= 1000000000L) {
        until.tv_sec++;
        until.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&d->lock);
    for (;;) {
        int i = d->resized ? -1 : find_slot(d, clamp_time(d, time_us));
        if (i >= 0 && d->slots[i].image->width == d->out_w && d->slots[i].image->height == d->out_h) {
            const AVFrame *image = d->slots[i].image;
            if (out)
                for (int y = 0; y < image->height; y++)
                    memcpy(out + (size_t)y * stride, image->data[0] + (size_t)y * image->linesize[0],
                           (size_t)image->width * 4);
            if (pts_us)
                *pts_us = d->slots[i].pts;
            d->wanted = time_us;
            pthread_cond_broadcast(&d->wake);
            result = 1;
            break;
        }
        if (d->failed) {
            result = -1;
            break;
        }
        d->wanted = time_us;
        d->ask = 1;
        pthread_cond_broadcast(&d->wake);
        if (wait_ms <= 0 || pthread_cond_timedwait(&d->came, &d->lock, &until) == ETIMEDOUT)
            break;
    }
    pthread_mutex_unlock(&d->lock);
    return result;
}

SV_API void sv_set_log_level(int level)
{
    av_log_set_level(level);
}

SV_API void sv_stats(SvDecoder *d, int64_t *out)
{
    pthread_mutex_lock(&d->lock);
    memcpy(out, d->stats, sizeof(d->stats));
    pthread_mutex_unlock(&d->lock);
}

/* `src` (premultiplied BGRA) over `dst` (BGRA, opaque) at x, y. */
SV_API void sv_blend(uint8_t *dst, int dw, int dh, int dstride, const uint8_t *src, int sw, int sh, int sstride,
                     int x, int y)
{
    int x0 = x < 0 ? -x : 0, y0 = y < 0 ? -y : 0;
    int x1 = x + sw > dw ? dw - x : sw, y1 = y + sh > dh ? dh - y : sh;

    for (int row = y0; row < y1; row++) {
        const uint8_t *s = src + (size_t)row * sstride + (size_t)x0 * 4;
        uint8_t *o = dst + (size_t)(row + y) * dstride + (size_t)(x0 + x) * 4;
        for (int n = (x1 - x0) * 4; n > 0; n -= 4, s += 4, o += 4) {
            unsigned keep = 255 - s[3];
            for (int c = 0; c < 3; c++) {
                unsigned v = o[c] * keep + 128;
                o[c] = (uint8_t)(s[c] + ((v + (v >> 8)) >> 8));
            }
            o[3] = 255;
        }
    }
}

/* A BGRA pixel's four bytes spread over a 64-bit word, 16 bits each, so
 * one multiplication weighs all four; and back. */
static inline uint64_t spread(uint32_t p)
{
    uint64_t v = p;
    v = (v | (v << 16)) & 0x0000FFFF0000FFFFULL;
    return (v | (v << 8)) & 0x00FF00FF00FF00FFULL;
}

static inline uint32_t squeeze(uint64_t v)
{
    v = (v | (v >> 8)) & 0x0000FFFF0000FFFFULL;
    return (uint32_t)(v | (v >> 16));
}

#define LANES 0x00FF00FF00FF00FFULL

/* `src` (premultiplied BGRA, sw by sh) over `dst` (BGRA, opaque), stretched
 * into the rectangle x, y, w, h of it, which may start and end within a
 * pixel: sampled between its four nearest pixels, and a pixel the
 * rectangle covers in part takes that part of it. */
SV_API void sv_blend_scaled(uint8_t *dst, int dw, int dh, int dstride, const uint8_t *src, int sw, int sh,
                            int sstride, double x, double y, double w, double h)
{
    int px0, px1, py0, py1, n;
    int32_t *left, *right;
    uint16_t *across, *cover;

    if (w <= 0 || h <= 0 || sw <= 0 || sh <= 0)
        return;
    if (x == (int)x && y == (int)y && w == sw && h == sh) {
        sv_blend(dst, dw, dh, dstride, src, sw, sh, sstride, (int)x, (int)y);
        return;
    }
    px0 = x < 0 ? 0 : (int)x;
    py0 = y < 0 ? 0 : (int)y;
    px1 = x + w > dw ? dw : (int)(x + w) + ((x + w) > (int)(x + w));
    py1 = y + h > dh ? dh : (int)(y + h) + ((y + h) > (int)(y + h));
    n = px1 - px0;
    if (n <= 0 || py1 <= py0)
        return;
    left = malloc(sizeof(int32_t) * 2 * n);
    across = malloc(sizeof(uint16_t) * 2 * n);
    if (!left || !across) {
        free(left);
        free(across);
        return;
    }
    right = left + n;
    cover = across + n;
    for (int i = 0; i < n; i++) {
        double lo = px0 + i > x ? px0 + i : x, hi = px0 + i + 1 < x + w ? px0 + i + 1 : x + w;
        double u = (px0 + i + 0.5 - x) * sw / w - 0.5;
        int whole;
        if (u < 0)
            u = 0;
        if (u > sw - 1)
            u = sw - 1;
        whole = (int)u;
        left[i] = whole * 4;
        right[i] = (whole + 1 < sw ? whole + 1 : whole) * 4;
        across[i] = (uint16_t)((u - whole) * 256 + 0.5);
        cover[i] = (uint16_t)((hi > lo ? hi - lo : 0) * 256 + 0.5);
    }
    for (int py = py0; py < py1; py++) {
        double lo = py > y ? py : y, hi = py + 1 < y + h ? py + 1 : y + h;
        double v = (py + 0.5 - y) * sh / h - 0.5;
        unsigned down, tall = (unsigned)((hi > lo ? hi - lo : 0) * 256 + 0.5);
        const uint8_t *top, *bottom;
        uint8_t *o = dst + (size_t)py * dstride + (size_t)px0 * 4;
        int whole;

        if (v < 0)
            v = 0;
        if (v > sh - 1)
            v = sh - 1;
        whole = (int)v;
        down = (unsigned)((v - whole) * 256 + 0.5);
        top = src + (size_t)whole * sstride;
        bottom = src + (size_t)(whole + 1 < sh ? whole + 1 : whole) * sstride;
        for (int i = 0; i < n; i++, o += 4) {
            uint32_t a, b, c, e, under;
            uint64_t one, two, mix, keep;
            unsigned f = across[i], part = (cover[i] * tall) >> 8;

            memcpy(&a, top + left[i], 4);
            memcpy(&b, top + right[i], 4);
            memcpy(&c, bottom + left[i], 4);
            memcpy(&e, bottom + right[i], 4);
            if (!(a | b | c | e))
                continue;
            one = ((spread(a) * (256 - f) + spread(b) * f) >> 8) & LANES;
            two = ((spread(c) * (256 - f) + spread(e) * f) >> 8) & LANES;
            mix = ((one * (256 - down) + two * down) >> 8) & LANES;
            if (part < 256)
                mix = ((mix * part) >> 8) & LANES;
            if (!mix)
                continue;
            memcpy(&under, o, 4);
            keep = spread(under) * (255 - (unsigned)(mix >> 48)) + 0x0080008000800080ULL;
            keep = ((keep + ((keep >> 8) & LANES)) >> 8) & LANES;
            under = squeeze(mix + keep) | 0xFF000000u;
            memcpy(o, &under, 4);
        }
    }
    free(left);
    free(across);
}
