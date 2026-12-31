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
 *   int        sv_has(decoder, time_us)        whether that frame is decoded (nothing asked)
 *   void       sv_stats(decoder, int64_t[4])   seeks, decoded, converted, retries
 *   int        sv_set_key(decoder, &key)       a screen's colour taken out of its frames (below), NULL: none
 *   int        sv_key(pixels, width, height, stride, &key, threads)   the same, of one BGRA picture
 *   void       sv_close(decoder)
 *   unsigned   sv_linked(void)                 the libavcodec running, as avcodec_version() has it
 *   int        sv_decodes(name)                whether a format ("av1") is decoded here with no GPU's help
 *   void       sv_set_log_level(level)         FFmpeg's own messages (AV_LOG_*)
 *   void       sv_blend(...)                   a premultiplied BGRA picture over another
 *   void       sv_blend_scaled(...)            the same, stretched into a rectangle
 *   void       sv_blend_through(...)           the same, faded and through a selection
 *   int        sv_bounds(...)                  where a selection is
 *   int        sv_soften(...)                  a selection's edge made soft
 *   int        sv_soften_by(...)               the same, by a Gaussian
 *   int        sv_blur(...)                    a frame blurred or in squares, through a selection
 *   uint8_t   *sv_picture(data, size, &w, &h)  a PNG's or a WebP's pixels (sv_free)
 *   int        sv_file_tags(path, out, size)   what a file says of itself, a line each
 *   uint8_t   *sv_file_cover(path, &size)     the picture attached to it, as stored (sv_free)
 *   SvSound   *sv_sound_open(path, rate, error, error_size)
 *   int        sv_sound_read(sound, start, count, out)   its sound, from any sample on
 *   void       sv_sound_info(sound, int64_t[4])
 *   void       sv_sound_close(sound)
 *
 * Frames come as BGRA, premultiplied where the file's picture is
 * see-through (opaque otherwise, the fourth byte 255), and turned as the
 * file says its picture is to be shown (a phone's video held upright):
 * the size asked for is the turned picture's.
 *
 * Frames are kept from `behind` before the time last asked for to `ahead`
 * after it, so playing on and stepping back are both served from memory;
 * older ones are let go as new ones come.
 * A time outside that is reached by decoding on (no frame converted on the
 * way) when no keyframe lies between, else by seeking to the keyframe
 * before it.
 *
 * Only FFmpeg's stable calls, so the same source builds against FFmpeg 6,
 * 7 and 8. POSIX threads: on Windows MinGW's, linked into the library
 * (build.sh).
 *
 * SV_DAV1D: dav1d, VideoLAN's AV1 decoder, built into the library (build.sh,
 * DAV1D=). It decodes AV1 where the FFmpeg the library runs on does not by
 * itself: PySide6's own (Windows, macOS) has only FFmpeg's `av1`, which
 * hands the work to a GPU, and the engine uses none. FFmpeg still reads
 * the file and gives the stream's packets, dav1d makes the pictures, and
 * from there on a frame is a frame. Where FFmpeg has a decoder of its own
 * (libdav1d, in the Linux packages), that one is used. Asked for by name,
 * "dav1d" as sv_open_with's decoder, it is used whatever FFmpeg has.
 */
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/channel_layout.h>
#include <libavutil/display.h>
#include <libavutil/imgutils.h>
#include <libavutil/opt.h>
#include <libavutil/pixdesc.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>

#ifdef SV_DAV1D
#include <dav1d/dav1d.h>
#if DAV1D_API_VERSION_MAJOR < 6
#error "dav1d 1.0 or later"
#endif
#endif

#ifdef _WIN32
#define SV_API __declspec(dllexport)
#else
#define SV_API __attribute__((visibility("default")))
#endif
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
    /* Whether the picture is shown on its side (turned a quarter): its
     * width and height above are the file's, the frames' the other way. */
    int32_t transposed;
} SvInfo;

/* How an untagged picture's colours are read: as the preview reads the
 * video's (BT.709 above 576 lines, BT.601 up to them), or as the `ffmpeg`
 * program does (BT.601), which is how a Video element's render is made. */
enum { SV_COLORS_PREVIEW = 0, SV_COLORS_FFMPEG = 1 };

/* A green (or blue) screen's colour, to be made see-through ("the key",
 * below): the colour as shown, red, green and blue, 0 to 255; how much of
 * it a pixel holds, 0 to 1, below which it is all kept (`low`) and above
 * which it is all gone (`high`); how much of the light the screen threw on
 * what is before it is taken away (`spill`, 0 to 1); and `matte`, to see
 * what is kept (white) and what is not (black) in the picture's place. */
typedef struct SvKey {
    float red, green, blue;
    float low, high, spill;
    int32_t matte;
} SvKey;

/* `raw`: the frame as decoded, kept where a key is on so that another key
 * needs no decoding; `key`: which of the decoder's keys `image` was made
 * with (SvDecoder.key_number). */
typedef struct Slot {
    int64_t pts;
    AVFrame *image, *raw;
    int key;
} Slot;

/* A swscale context and what it is for. */
typedef struct Scaler {
    struct SwsContext *sws;
    int made[10];
} Scaler;

typedef struct SvDecoder {
    AVFormatContext *format;
    AVCodecContext *codec;
    AVStream *stream;
    AVPacket *packet;
#ifdef SV_DAV1D
    /* dav1d in FFmpeg's decoder's place, and a packet it has not taken yet. */
    Dav1dContext *dav1d;
    Dav1dData dav1d_data;
#endif
    int index, draining, sws_threads, colors;
    int64_t start_us, frame_us;
    /* How the picture is turned to be shown: a point x, y of the file's
     * goes to turn[0] x + turn[2] y, turn[1] x + turn[3] y (moved back
     * into the picture). */
    int turn[4], turned, transposed;

    struct SwsContext *sws;
    int sws_key[8];
    AVBufferPool *pool;
    int pool_size;
    /* For the key: the frame in planes of 8 bits, keyed at its own size,
     * and what makes one of the other. */
    AVFrame *planes, *keyed;
    Scaler to_planes, to_size;

    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t wake, came;

    /* Under the lock. */
    Slot *slots;
    int count, capacity;
    int out_w, out_h, scaler, ahead, behind;
    int64_t wanted, first_pts;
    int ask, resized, stop, eof, failed, started;
    /* The key, whether there is one, and its number: another each time. */
    SvKey key;
    int key_on, key_number, rekey;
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

static void free_slot(Slot *slot)
{
    av_frame_free(&slot->image);
    av_frame_free(&slot->raw);
}

static void clear_slots(SvDecoder *d)
{
    for (int i = 0; i < d->count; i++)
        free_slot(&d->slots[i]);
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
        free_slot(&d->slots[i]);
    memmove(d->slots, d->slots + drop, sizeof(Slot) * (d->count - drop));
    d->count -= drop;
}

/* `image` kept as the frame at `pts`, made with key `key`, and `raw`, what
 * it was made of (NULL: not kept): both are the slot's from here on. */
static void push_slot(SvDecoder *d, int64_t pts, AVFrame *image, AVFrame *raw, int key)
{
    if (!image) {
        /* No memory to key it: said, or it would be waited for, for ever. */
        if (d->key_on)
            d->failed = 1;
        av_frame_free(&raw);
        return;
    }
    trim_slots(d);
    if (d->count == d->capacity) {
        free_slot(&d->slots[0]);
        memmove(d->slots, d->slots + 1, sizeof(Slot) * (d->count - 1));
        d->count--;
    }
    d->slots[d->count].pts = pts;
    d->slots[d->count].image = image;
    d->slots[d->count].raw = raw;
    d->slots[d->count].key = key;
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

/* The file's display matrix as a turn by quarters and a flip, when it is
 * one: any other (a picture leaning a few degrees) is shown as it is. */
static void read_turn(SvDecoder *d)
{
    const int32_t *matrix = NULL;
    int turn[4];

    d->turn[0] = d->turn[3] = 1;
    d->turn[1] = d->turn[2] = 0;
    d->turned = d->transposed = 0;
#if LIBAVCODEC_VERSION_INT >= AV_VERSION_INT(60, 31, 102)
    const AVPacketSideData *side = av_packet_side_data_get(d->stream->codecpar->coded_side_data,
                                                           d->stream->codecpar->nb_coded_side_data,
                                                           AV_PKT_DATA_DISPLAYMATRIX);
    matrix = side ? (const int32_t *)side->data : NULL;
#else
    matrix = (const int32_t *)av_stream_get_side_data(d->stream, AV_PKT_DATA_DISPLAYMATRIX, NULL);
#endif
    if (!matrix)
        return;
    for (int i = 0; i < 4; i++) {
        double value = matrix[i < 2 ? i : i + 1] / 65536.0;
        turn[i] = value > 0.5 ? 1 : value < -0.5 ? -1 : 0;
    }
    if (abs(turn[0]) + abs(turn[2]) != 1 || abs(turn[1]) + abs(turn[3]) != 1 || abs(turn[0]) + abs(turn[1]) != 1)
        return;
    memcpy(d->turn, turn, sizeof(turn));
    d->transposed = turn[0] == 0;
    d->turned = !(turn[0] == 1 && turn[3] == 1);
}

static AVFrame *blank(SvDecoder *d, int w, int h)
{
    AVFrame *out = av_frame_alloc();
    if (!out || !d->pool)
        goto fail;
    out->buf[0] = av_buffer_pool_get(d->pool);
    if (!out->buf[0])
        goto fail;
    out->format = AV_PIX_FMT_BGRA;
    out->width = w;
    out->height = h;
    out->data[0] = out->buf[0]->data;
    out->linesize[0] = FFALIGN(w * 4, 64);
    return out;
fail:
    av_frame_free(&out);
    return NULL;
}

/* `src` turned into `dst` (each BGRA, `dst` the turned size). */
static void turn_into(const SvDecoder *d, const AVFrame *src, AVFrame *dst)
{
    const int a = d->turn[0], b = d->turn[1], c = d->turn[2], e = d->turn[3];
    const int sw = src->width, sh = src->height;
    const int tx = -((a < 0 ? a * (sw - 1) : 0) + (c < 0 ? c * (sh - 1) : 0));
    const int ty = -((b < 0 ? b * (sw - 1) : 0) + (e < 0 ? e * (sh - 1) : 0));
    /* The matrix is a turn: its inverse is itself, laid the other way. */
    const ptrdiff_t step = (ptrdiff_t)c * src->linesize[0] + a * 4;

    for (int q = 0; q < dst->height; q++) {
        int x = -a * tx + b * (q - ty), y = -c * tx + e * (q - ty);
        const uint8_t *in = src->data[0] + (ptrdiff_t)y * src->linesize[0] + (ptrdiff_t)x * 4;
        uint32_t *out = (uint32_t *)(dst->data[0] + (size_t)q * dst->linesize[0]);
        for (int p = 0; p < dst->width; p++, in += step)
            memcpy(out + p, in, 4);
    }
}

/* ------------------------------------------------------------- the key */
/* A screen's colour made see-through (chroma key). What a pixel holds of
 * the screen is measured, not whether it is like it: a pixel is some of
 * the screen and some of what is before it, so at a hair, a soft edge or a
 * moving hand the screen's share is somewhere between, and taking that
 * share of the screen's own colour away leaves the rest as it was, already
 * multiplied by how much of it there is.
 *
 * The share is worked out on the colour alone (Cb and Cr): how far the
 * pixel goes the screen's way, less how far it goes beside it, over how
 * far the screen itself goes. Skin, or a grey, does not go that way at all.
 *
 * No screen is lit evenly. Its colour is not the one picked but a map of
 * it over the picture, MAP_W by MAP_H, worked out from each frame alone (so
 * a frame is the same however it is come to): in each cell, the pixels
 * that are the screen; where it is hidden, what it is around.
 *
 * Most files keep one colour for four pixels. It is put back with the
 * brightness for a guide, which has every pixel: a pixel takes its colour
 * from the neighbours as bright as it is. */
enum { MAP_W = 32, MAP_H = 18, MAP_BINS = 64, KEY_BANDS = 8 };

typedef struct KeyMap {
    float y[MAP_H][MAP_W], u[MAP_H][MAP_W], v[MAP_H][MAP_W];
} KeyMap;

/* A picture as the key reads it: planes of 8 bits (`a` NULL: opaque), the
 * colour ones smaller by `sx` and `sy` halvings; or `bgra` in their place.
 * A colour's numbers from the plane's: (y - y_from) * y_by, (u - 128) * c_by. */
typedef struct KeyJob {
    const uint8_t *y, *u, *v, *bgra;
    int ys, us, vs, bs;
    int w, h, sx, sy;
    float y_from, y_by, c_by, kr, kb;
    const SvKey *key;
    const KeyMap *map;
    uint8_t *out;
    int os;
    int from, to, failed;
} KeyJob;

static inline float least(float a, float b) { return a < b ? a : b; }
static inline float most(float a, float b) { return a > b ? a : b; }

/* Red's and blue's share of brightness in a matrix (SWS_CS_*). */
static void matrix_shares(int matrix, float *kr, float *kb)
{
    *kr = matrix == SWS_CS_ITU709 ? 0.2126f : matrix == SWS_CS_BT2020 ? 0.2627f : 0.299f;
    *kb = matrix == SWS_CS_ITU709 ? 0.0722f : matrix == SWS_CS_BT2020 ? 0.0593f : 0.114f;
}

static void key_color(const KeyJob *j, float r, float g, float b, float *y, float *u, float *v)
{
    *y = j->kr * r + (1 - j->kr - j->kb) * g + j->kb * b;
    *u = (b - *y) / (2 * (1 - j->kb));
    *v = (r - *y) / (2 * (1 - j->kr));
}

/* The colour at a place of the colour planes, and the brightness there. */
static inline void key_sample(const KeyJob *j, int x, int y, float *py, float *pu, float *pv)
{
    if (j->bgra) {
        const uint8_t *p = j->bgra + (size_t)y * j->bs + (size_t)x * 4;
        key_color(j, p[2], p[1], p[0], py, pu, pv);
        return;
    }
    *py = (j->y[(size_t)(y << j->sy) * j->ys + (x << j->sx)] - j->y_from) * j->y_by;
    *pu = (j->u[(size_t)y * j->us + x] - 128) * j->c_by;
    *pv = (j->v[(size_t)y * j->vs + x] - 128) * j->c_by;
}

/* The screen's colour over the picture. */
static void key_map(const KeyJob *j, KeyMap *map)
{
    const int cw = j->bgra ? j->w : j->w >> j->sx, ch = j->bgra ? j->h : j->h >> j->sy;
    float ky, ku, kv, over, value[MAP_H][MAP_W];
    unsigned char seen[MAP_H][MAP_W], done[MAP_H][MAP_W];
    float rank[MAP_W * MAP_H], best = 0;
    int from[MAP_W * MAP_H], seed = -1;

    key_color(j, j->key->red, j->key->green, j->key->blue, &ky, &ku, &kv);
    over = 1 / most(ku * ku + kv * kv, 1);
    memset(seen, 0, sizeof(seen));
    memset(done, 0, sizeof(done));
    for (int cy = 0; cy < MAP_H; cy++)
        for (int cx = 0; cx < MAP_W; cx++) {
            const int x0 = cx * cw / MAP_W, x1 = (cx + 1) * cw / MAP_W;
            const int y0 = cy * ch / MAP_H, y1 = (cy + 1) * ch / MAP_H;
            const int stepx = FFMAX(1, (x1 - x0) / 14), stepy = FFMAX(1, (y1 - y0) / 14);
            int bins[MAP_BINS] = {0}, asked = 0, green = 0, count = 0, at, left;
            float sy = 0, su = 0, sv = 0, high, y, u, v;

            for (int py = y0; py < y1; py += stepy)
                for (int px = x0; px < x1; px += stepx) {
                    float share;
                    key_sample(j, px, py, &y, &u, &v);
                    share = (u * ku + v * kv - fabsf(u * kv - v * ku)) * over;
                    asked++;
                    if (share > 0.25f) {
                        bins[FFMIN(MAP_BINS - 1, (int)(share * MAP_BINS / 2))]++;
                        green++;
                    }
                }
            map->y[cy][cx] = ky;
            map->u[cy][cx] = ku;
            map->v[cy][cx] = kv;
            value[cy][cx] = 1;
            if (!asked || green * 7 < asked)
                continue;
            /* The screen is what goes its way furthest there, but for the
             * tenth that is noise; the rest is mixed with something. */
            for (at = MAP_BINS - 1, left = green / 10; at > 0 && left >= bins[at]; at--)
                left -= bins[at];
            high = (at + 0.5f) * 2 / MAP_BINS;
            if (high < 0.45f)
                continue;
            for (int py = y0; py < y1; py += stepy)
                for (int px = x0; px < x1; px += stepx) {
                    float share;
                    key_sample(j, px, py, &y, &u, &v);
                    share = (u * ku + v * kv - fabsf(u * kv - v * ku)) * over;
                    if (share > high * 0.85f) {
                        sy += y;
                        su += u;
                        sv += v;
                        count++;
                    }
                }
            if (count * 7 < asked)
                continue;
            map->y[cy][cx] = sy / count;
            map->u[cy][cx] = su / count;
            map->v[cy][cx] = sv / count;
            value[cy][cx] = (su * ku + sv * kv) / count * over;
            seen[cy][cx] = 1;
            if (value[cy][cx] > best) {
                best = value[cy][cx];
                seed = cy * MAP_W + cx;
            }
        }
    if (seed < 0)
        return;                     /* no screen in this frame: the colour picked, all over */
    /* From the brightest cell on, neighbour by neighbour, the ones most like
     * the screen first: one where it is hidden, or much duller than beside
     * it (something greenish worn, not the screen), takes its neighbour's. */
    /* (`rank` and `from`: of a cell beside one that is done, how near the
     * front it stands, and which of those beside it.) */
    for (int i = 0; i < MAP_W * MAP_H; i++)
        rank[i] = -1;
    for (int at = seed; at >= 0;) {
        static const int way[4][2] = {{1, 0}, {-1, 0}, {0, 1}, {0, -1}};
        const int x = at % MAP_W, y = at / MAP_W, hidden = at != seed && rank[at] < 1;

        if (hidden) {
            const int fx = from[at] % MAP_W, fy = from[at] / MAP_W;
            map->y[y][x] = map->y[fy][fx];
            map->u[y][x] = map->u[fy][fx];
            map->v[y][x] = map->v[fy][fx];
            value[y][x] = value[fy][fx];
        }
        done[y][x] = 1;
        for (int i = 0; i < 4; i++) {
            int nx = x + way[i][0], ny = y + way[i][1], next = ny * MAP_W + nx;
            float here;
            if (nx < 0 || ny < 0 || nx >= MAP_W || ny >= MAP_H || done[ny][nx])
                continue;
            here = seen[ny][nx] && value[ny][nx] >= 0.72f * value[y][x] ? 1 + value[ny][nx] : 0.1f * value[y][x];
            if (here > rank[next]) {
                rank[next] = here;
                from[next] = at;
            }
        }
        at = -1;
        for (int i = 0; i < MAP_W * MAP_H; i++)
            if (rank[i] >= 0 && !done[i / MAP_W][i % MAP_W] && (at < 0 || rank[i] > rank[at]))
                at = i;
    }
    /* Its cells run into one another. */
    for (int pass = 0; pass < 2; pass++) {
        float (*planes[3])[MAP_W] = {map->y, map->u, map->v};
        for (int c = 0; c < 3; c++) {
            float was[MAP_H][MAP_W];
            memcpy(was, planes[c], sizeof(was));
            for (int y = 0; y < MAP_H; y++)
                for (int x = 0; x < MAP_W; x++) {
                    int l = FFMAX(0, x - 1), r = FFMIN(MAP_W - 1, x + 1);
                    int t = FFMAX(0, y - 1), b = FFMIN(MAP_H - 1, y + 1);
                    planes[c][y][x] = (was[t][l] + was[t][r] + was[b][l] + was[b][r]
                        + 2 * (was[t][x] + was[b][x] + was[y][l] + was[y][r]) + 4 * was[y][x]) / 16;
                }
        }
    }
}

/* A row of the map as wide as the picture, between its cells' middles. */
static void map_row(float (*plane)[MAP_W], int y, int w, int h, float *out)
{
    float down = most(0, least(MAP_H - 1, (y + 0.5f) * MAP_H / h - 0.5f));
    int t = FFMIN(MAP_H - 2, (int)down);
    float part = down - t, cells[MAP_W];

    for (int c = 0; c < MAP_W; c++)
        cells[c] = plane[t][c] + (plane[t + 1][c] - plane[t][c]) * part;
    for (int c = -1; c < MAP_W; c++) {
        /* From the middle of cell c to the middle of the next. */
        int from = c < 0 ? 0 : (int)(((int64_t)(2 * c + 1) * w) / (2 * MAP_W));
        int to = c == MAP_W - 1 ? w : (int)(((int64_t)(2 * c + 3) * w) / (2 * MAP_W));
        float a = cells[FFMAX(c, 0)], b = cells[FFMIN(c + 1, MAP_W - 1)], step = (b - a) / FFMAX(1, to - from);
        for (int x = from; x < to; x++)
            out[x] = a + step * (x - from);
    }
}

/* Loops of their own, their rows told apart (`restrict`), so the compiler
 * takes several pixels at a time: three times as fast. */

/* A row's colour, two pixels for each of `cw` samples: the first stands
 * where the sample does, the second between it and the next. Of the
 * samples around them, in this row of samples and (as much as `far`) in the
 * one beside it, those as bright as the pixel (`bright`) count for more.
 * `n`: brightness, Cb and Cr of the one row, then of the other, each `step`
 * after the last. */
static void guide_row(int cw, int step, float by, float far, const float *restrict bright, const float *restrict n,
                      float *restrict u, float *restrict v)
{
    const float *l0 = n, *a0 = l0 + step, *b0 = a0 + step, *l1 = b0 + step, *a1 = l1 + step, *b1 = a1 + step;
    const float near = 1 - far, zero = 128 * by;

    for (int x = 0; x < cw; x++) {
        float d0 = l0[x] - bright[2 * x], d1 = l1[x] - bright[2 * x];
        float w0 = near / (20 + d0 * d0), w1 = far / (20 + d1 * d1), all = by / (w0 + w1);
        float e0 = l0[x] - bright[2 * x + 1], e1 = l0[x + 1] - bright[2 * x + 1];
        float e2 = l1[x] - bright[2 * x + 1], e3 = l1[x + 1] - bright[2 * x + 1];
        float v0 = near / (20 + e0 * e0), v1 = near / (20 + e1 * e1);
        float v2 = far / (20 + e2 * e2), v3 = far / (20 + e3 * e3), sum = by / (v0 + v1 + v2 + v3);

        u[2 * x] = (w0 * a0[x] + w1 * a1[x]) * all - zero;
        v[2 * x] = (w0 * b0[x] + w1 * b1[x]) * all - zero;
        u[2 * x + 1] = (v0 * a0[x] + v1 * a0[x + 1] + v2 * a1[x] + v3 * a1[x + 1]) * sum - zero;
        v[2 * x + 1] = (v0 * b0[x] + v1 * b0[x + 1] + v2 * b1[x] + v3 * b1[x + 1]) * sum - zero;
    }
}

/* A row of samples for it, and the brightness where they stand (`w` wide). */
static void sample_row(int cw, int w, const uint8_t *restrict y, const uint8_t *restrict u,
                       const uint8_t *restrict v, float *restrict l, float *restrict a, float *restrict b)
{
    for (int x = 0; x < w / 2; x++)
        l[x] = y[2 * x];
    if (w & 1)
        l[cw - 1] = y[w - 1];
    for (int x = 0; x < cw; x++)
        a[x] = u[x];
    for (int x = 0; x < cw; x++)
        b[x] = v[x];
    l[cw] = l[cw - 1];
    a[cw] = a[cw - 1];
    b[cw] = b[cw - 1];
}

/* How soon a pixel that holds some of the screen is taken for a mix of it
 * and something else (take_row): at an eighth of the screen's colour, all.
 * More, and greenish clothes go; less, and skin blurred over a green
 * screen keeps a green rim. */
#define MIX 8.0f

/* What the rows below are worked out with. */
typedef struct KeyNumbers {
    float low, over, spill, red_v, green_u, green_v, blue_u;
} KeyNumbers;

/* A row keyed: `y`, `u`, `v` its colour, `ky`, `ku`, `kv` the screen's,
 * `a` how much of it there is (0 to 1); red, green and blue out, and how
 * much of it is kept, in `y`'s place. */
static void take_row(int w, const KeyNumbers *numbers, float *restrict y, const float *restrict u,
                     const float *restrict v, const float *restrict ky, const float *restrict ku,
                     const float *restrict kv, const float *restrict a, float *restrict r, float *restrict g,
                     float *restrict b)
{
    const float low = numbers->low, over = numbers->over, spill = numbers->spill;
    const float red_v = numbers->red_v, green_u = numbers->green_u, green_v = numbers->green_v;
    const float blue_u = numbers->blue_u;

    for (int x = 0; x < w; x++) {
        float su = ku[x], sv = kv[x], one = 1 / (su * su + sv * sv + 1e-3f);
        float along = (u[x] * su + v[x] * sv) * one, beside = fabsf(u[x] * sv - v[x] * su) * one;
        /* A colour beside the screen's (a yellow one, for a green) is one of
         * its own, not the screen's; but in a pixel known to be a mix, it is
         * what is in front, skin say, that takes it aside, and the less it
         * is let count the nearer the share is to the true one. */
        float mixed = least(1, most(0, along - beside) * MIX);
        float gone = least(1, most(0, (along - beside * (1 - mixed) - low) * over));
        float light = y[x] - gone * ky[x], pu = u[x] - gone * su, pv = v[x] - gone * sv;
        /* What still goes the screen's way is its light on what is kept. */
        float extra = most(0, (pu * su + pv * sv) * one - fabsf(pu * sv - pv * su) * one * (1 - mixed)) * spill;
        float kept = 255 * (1 - gone);

        pu -= extra * su;
        pv -= extra * sv;
        r[x] = least(kept, most(0, light + red_v * pv)) * a[x];
        g[x] = least(kept, most(0, light - green_u * pu - green_v * pv)) * a[x];
        b[x] = least(kept, most(0, light + blue_u * pu)) * a[x];
        y[x] = kept * a[x];
    }
}

/* The colour of a row's pixels, from colour planes smaller than it. */
static void colors_row(const KeyJob *j, int y, const float *bright, float *room, float *u, float *v)
{
    const int w = j->w, cw = AV_CEIL_RSHIFT(w, j->sx), ch = AV_CEIL_RSHIFT(j->h, j->sy);
    /* The colour's row this is in, and the one it is nearer to of the two beside. */
    const int row = y >> j->sy, other = j->sy ? FFMAX(0, FFMIN(ch - 1, (y & 1) ? row + 1 : row - 1)) : row;
    const float far = j->sy ? 0.25f : 0;
    const uint8_t *u0 = j->u + (size_t)row * j->us, *u1 = j->u + (size_t)other * j->us;
    const uint8_t *v0 = j->v + (size_t)row * j->vs, *v1 = j->v + (size_t)other * j->vs;
    const uint8_t *y0 = j->y + (size_t)(row << j->sy) * j->ys, *y1 = j->y + (size_t)(other << j->sy) * j->ys;
    const int step = cw + 1;

    if (!j->sx) {
        for (int x = 0; x < w; x++) {
            u[x] = (u0[x] - 128) * j->c_by;
            v[x] = (v0[x] - 128) * j->c_by;
        }
        return;
    }
    sample_row(cw, w, y0, u0, v0, room, room + step, room + 2 * (size_t)step);
    sample_row(cw, w, y1, u1, v1, room + 3 * (size_t)step, room + 4 * (size_t)step, room + 5 * (size_t)step);
    guide_row(cw, step, j->c_by, far, bright, room, u, v);
}

static void *key_rows(void *arg)
{
    KeyJob *j = arg;
    const int w = j->w;
    const float red_v = 2 * (1 - j->kr), blue_u = 2 * (1 - j->kb), kg = 1 - j->kr - j->kb;
    const KeyNumbers numbers = {j->key->low, 1 / most(j->key->high - j->key->low, 0.02f), j->key->spill, red_v,
                                2 * j->kb * (1 - j->kb) / kg, 2 * j->kr * (1 - j->kr) / kg, blue_u};
    /* Rows as wide as the picture and one more, for one an odd number wide. */
    const int step = w + 1;
    float *room = malloc(sizeof(float) * ((size_t)step * 14 + 16));
    float *restrict py = room, *restrict pu, *restrict pv, *restrict ky, *restrict ku, *restrict kv, *restrict pa;
    float *restrict r, *restrict g, *restrict b;

    if (!room) {
        j->failed = 1;
        return NULL;
    }
    pu = py + step; pv = pu + step; ky = pv + step; ku = ky + step; kv = ku + step; pa = kv + step;
    r = pa + step; g = r + step; b = g + step;
    for (int x = 0; x < w; x++)
        pa[x] = 1;
    for (int y = j->from; y < j->to; y++) {
        uint8_t *restrict out = j->out + (size_t)y * j->os;

        map_row(((KeyMap *)j->map)->y, y, w, j->h, ky);
        map_row(((KeyMap *)j->map)->u, y, w, j->h, ku);
        map_row(((KeyMap *)j->map)->v, y, w, j->h, kv);
        if (j->bgra) {
            const uint8_t *in = j->bgra + (size_t)y * j->bs;
            const float u_by = 1 / blue_u, v_by = 1 / red_v, kr = j->kr, kb = j->kb;
            for (int x = 0; x < w; x++) {
                float blue = in[4 * x], green = in[4 * x + 1], red = in[4 * x + 2];
                py[x] = kr * red + kg * green + kb * blue;
                pu[x] = (blue - py[x]) * u_by;
                pv[x] = (red - py[x]) * v_by;
                pa[x] = in[4 * x + 3] * (1 / 255.0f);
            }
        } else {
            const uint8_t *in = j->y + (size_t)y * j->ys;
            for (int x = 0; x < w; x++)
                py[x] = in[x];
            py[w] = in[w - 1];
            colors_row(j, y, py, b + step, pu, pv);
            for (int x = 0; x < w; x++)
                py[x] = (py[x] - j->y_from) * j->y_by;
        }
        take_row(w, &numbers, py, pu, pv, ky, ku, kv, pa, r, g, b);
        if (j->key->matte)
            for (int x = 0; x < w; x++) {
                out[4 * x] = out[4 * x + 1] = out[4 * x + 2] = (uint8_t)(int)(py[x] + 0.5f);
                out[4 * x + 3] = 255;
            }
        else
            for (int x = 0; x < w; x++) {
                out[4 * x] = (uint8_t)(int)(b[x] + 0.5f);
                out[4 * x + 1] = (uint8_t)(int)(g[x] + 0.5f);
                out[4 * x + 2] = (uint8_t)(int)(r[x] + 0.5f);
                out[4 * x + 3] = (uint8_t)(int)(py[x] + 0.5f);
            }
    }
    free(room);
    return NULL;
}

/* `whole` keyed, by as many as `threads` at once. 0, or -1. */
static int key_picture(KeyJob *whole, int threads)
{
    KeyMap map;
    KeyJob jobs[KEY_BANDS];
    pthread_t others[KEY_BANDS];
    int started[KEY_BANDS] = {0}, failed = 0;

    key_map(whole, &map);
    whole->map = &map;
    if (threads < 1 || (int64_t)whole->w * whole->h < 200000)
        threads = 1;
    threads = FFMIN(FFMIN(threads, KEY_BANDS), whole->h);
    for (int i = 0; i < threads; i++) {
        jobs[i] = *whole;
        jobs[i].from = (int)((int64_t)whole->h * i / threads);
        jobs[i].to = (int)((int64_t)whole->h * (i + 1) / threads);
        jobs[i].failed = 0;
    }
    for (int i = 1; i < threads; i++)
        started[i] = pthread_create(&others[i], NULL, key_rows, &jobs[i]) == 0;
    key_rows(&jobs[0]);
    for (int i = 1; i < threads; i++) {
        if (started[i])
            pthread_join(others[i], NULL);
        else
            key_rows(&jobs[i]);
    }
    for (int i = 0; i < threads; i++)
        failed |= jobs[i].failed;
    return failed ? -1 : 0;
}

/* A picture keyed where it stands: BGRA, not premultiplied, in; BGRA,
 * premultiplied, out. 0, or -1 with no memory for it. */
SV_API int sv_key(uint8_t *pixels, int width, int height, int stride, const SvKey *key, int threads)
{
    KeyJob job = {.bgra = pixels, .bs = stride, .w = width, .h = height, .key = key, .out = pixels, .os = stride};

    if (!pixels || !key || width < 1 || height < 1 || stride < width * 4)
        return -1;
    matrix_shares(SWS_CS_ITU709, &job.kr, &job.kb);
    return key_picture(&job, threads);
}

/* `scaler` set to make one kind of picture of another; `flags` SWS_*,
 * `matrix` and `full` how the first's colours are read, `kept` whether the
 * second keeps them so (else it is red, green and blue as shown). */
static int set_scaler(Scaler *scaler, int threads, int w, int h, int format, int to_w, int to_h, int to_format,
                      int flags, int matrix, int full, int kept)
{
    const int made[10] = {w, h, format, to_w, to_h, to_format, flags, matrix, full, kept};
    const int *numbers = sws_getCoefficients(matrix);

    if (scaler->sws && !memcmp(made, scaler->made, sizeof(made)))
        return 0;
    sws_freeContext(scaler->sws);
    scaler->sws = sws_alloc_context();
    if (!scaler->sws)
        return -1;
    av_opt_set_int(scaler->sws, "srcw", w, 0);
    av_opt_set_int(scaler->sws, "srch", h, 0);
    av_opt_set_int(scaler->sws, "src_format", format, 0);
    av_opt_set_int(scaler->sws, "dstw", to_w, 0);
    av_opt_set_int(scaler->sws, "dsth", to_h, 0);
    av_opt_set_int(scaler->sws, "dst_format", to_format, 0);
    av_opt_set_int(scaler->sws, "sws_flags", flags, 0);
    av_opt_set_int(scaler->sws, "threads", threads, 0);
    if (sws_init_context(scaler->sws, NULL, NULL) < 0) {
        sws_freeContext(scaler->sws);
        scaler->sws = NULL;
        return -1;
    }
    if (!is_rgb(format))
        sws_setColorspaceDetails(scaler->sws, numbers, full, kept ? numbers : sws_getCoefficients(SWS_CS_ITU709),
                                 kept ? full : 1, 0, 1 << 16, 1 << 16);
    memcpy(scaler->made, made, sizeof(made));
    return 0;
}

/* `*held` a picture of this size and format to write in, kept from one
 * frame to the next. */
static int room_for(AVFrame **held, int w, int h, int format)
{
    AVFrame *frame = *held;

    if (frame && frame->width == w && frame->height == h && frame->format == format)
        return 0;
    av_frame_free(held);
    frame = av_frame_alloc();
    if (!frame)
        return -1;
    frame->width = w;
    frame->height = h;
    frame->format = format;
    if (av_frame_get_buffer(frame, 0) < 0) {
        av_frame_free(&frame);
        return -1;
    }
    *held = frame;
    return 0;
}

/* `frame` keyed, at its own size, and then made `out`'s size (BGRA). Keyed
 * first: made smaller first, the edge's colours would be mixed ones. */
static int convert_keyed(SvDecoder *d, const AVFrame *frame, const SvKey *key, AVFrame *out, int scaler)
{
    static const int flags[] = {SWS_BILINEAR, SWS_BILINEAR, SWS_BICUBIC, SWS_AREA};
    const AVPixFmtDescriptor *desc = av_pix_fmt_desc_get(frame->format);
    const int w = frame->width, h = frame->height, matrix = matrix_of(d, frame), full = full_range(frame);
    const int same = out->width == w && out->height == h;
    AVFrame *to = out;
    KeyJob job = {.w = w, .h = h, .key = key};

    if (!desc)
        return -1;
    if (!same) {
        if (room_for(&d->keyed, w, h, AV_PIX_FMT_BGRA) < 0)
            return -1;
        to = d->keyed;
    }
    job.out = to->data[0];
    job.os = to->linesize[0];
    if (is_rgb(frame->format) || has_alpha(frame->format) || desc->nb_components < 3 || desc->log2_chroma_w > 1
        || desc->log2_chroma_h > desc->log2_chroma_w) {
        /* By way of red, green and blue. */
        if (set_scaler(&d->to_planes, d->sws_threads, w, h, frame->format, w, h, AV_PIX_FMT_BGRA,
                       SWS_BICUBIC | SWS_FULL_CHR_H_INT | SWS_ACCURATE_RND, matrix, full, 0) < 0
            || sws_scale_frame(d->to_planes.sws, to, frame) < 0)
            return -1;
        matrix_shares(SWS_CS_ITU709, &job.kr, &job.kb);
        job.bgra = to->data[0];
        job.bs = to->linesize[0];
    } else {
        const AVFrame *planes = frame;
        const int plain = desc->log2_chroma_h ? AV_PIX_FMT_YUV420P : desc->log2_chroma_w ? AV_PIX_FMT_YUV422P
            : AV_PIX_FMT_YUV444P;
        const int direct = frame->format == plain || frame->format == AV_PIX_FMT_YUVJ420P
            || frame->format == AV_PIX_FMT_YUVJ422P || frame->format == AV_PIX_FMT_YUVJ444P;

        if (!direct) {
            if (room_for(&d->planes, w, h, plain) < 0
                || set_scaler(&d->to_planes, d->sws_threads, w, h, frame->format, w, h, plain,
                              SWS_BICUBIC | SWS_ACCURATE_RND, matrix, full, 1) < 0
                || sws_scale_frame(d->to_planes.sws, d->planes, frame) < 0)
                return -1;
            planes = d->planes;
        }
        matrix_shares(matrix, &job.kr, &job.kb);
        job.y = planes->data[0];
        job.u = planes->data[1];
        job.v = planes->data[2];
        job.ys = planes->linesize[0];
        job.us = planes->linesize[1];
        job.vs = planes->linesize[2];
        job.sx = desc->log2_chroma_w;
        job.sy = desc->log2_chroma_h;
        job.y_from = full ? 0 : 16;
        job.y_by = full ? 1 : 255 / 219.0f;
        job.c_by = full ? 1 : 255 / 224.0f;
    }
    if (key_picture(&job, d->sws_threads) < 0)
        return -1;
    if (same)
        return 0;
    if (set_scaler(&d->to_size, d->sws_threads, w, h, AV_PIX_FMT_BGRA, out->width, out->height, AV_PIX_FMT_BGRA,
                   flags[scaler < 0 || scaler > 3 ? 1 : scaler] | SWS_FULL_CHR_H_INT | SWS_FULL_CHR_H_INP
                       | SWS_ACCURATE_RND, SWS_CS_ITU709, 1, 0) < 0
        || sws_scale_frame(d->to_size.sws, out, to) < 0)
        return -1;
    /* Premultiplied still: no colour past how much of it there is. */
    for (int y = 0; y < out->height; y++) {
        uint8_t *p = out->data[0] + (size_t)y * out->linesize[0];
        for (int x = 0; x < out->width; x++, p += 4)
            for (int c = 0; c < 3; c++)
                p[c] = p[c] < p[3] ? p[c] : p[3];
    }
    return 0;
}

/* `frame` as it is handed out: w by h, BGRA, keyed by `key` (NULL: not). */
static AVFrame *convert(SvDecoder *d, const AVFrame *frame, int w, int h, int scaler, const SvKey *key)
{
    /* Scaled as the file has it, then turned: `w` and `h` are the turned
     * picture's. */
    const int sw = d->transposed ? h : w, sh = d->transposed ? w : h;
    int made[8] = {frame->width, frame->height, frame->format, matrix_of(d, frame), full_range(frame), sw, sh, scaler};
    /* One pool for both: the larger of the two. */
    int size = FFMAX(FFALIGN(w * 4, 64) * h, FFALIGN(sw * 4, 64) * sh) + 64;
    AVFrame *out, *turned;

    if (!key && (!d->sws || memcmp(made, d->sws_key, sizeof(made)))) {
        static const int flags[] = {SWS_FAST_BILINEAR, SWS_BILINEAR, SWS_BICUBIC, SWS_AREA};
        sws_freeContext(d->sws);
        d->sws = sws_alloc_context();
        if (!d->sws)
            return NULL;
        av_opt_set_int(d->sws, "srcw", frame->width, 0);
        av_opt_set_int(d->sws, "srch", frame->height, 0);
        av_opt_set_int(d->sws, "src_format", frame->format, 0);
        av_opt_set_int(d->sws, "dstw", sw, 0);
        av_opt_set_int(d->sws, "dsth", sh, 0);
        av_opt_set_int(d->sws, "dst_format", AV_PIX_FMT_BGRA, 0);
        av_opt_set_int(d->sws, "sws_flags", flags[scaler < 0 || scaler > 3 ? 1 : scaler], 0);
        av_opt_set_int(d->sws, "threads", d->sws_threads, 0);
        if (sws_init_context(d->sws, NULL, NULL) < 0) {
            sws_freeContext(d->sws);
            d->sws = NULL;
            return NULL;
        }
        if (!is_rgb(frame->format))
            sws_setColorspaceDetails(d->sws, sws_getCoefficients(made[3]), made[4],
                                     sws_getCoefficients(SWS_CS_ITU709), 1, 0, 1 << 16, 1 << 16);
        memcpy(d->sws_key, made, sizeof(made));
    }
    if (!d->pool || d->pool_size != size) {
        av_buffer_pool_uninit(&d->pool);
        d->pool = av_buffer_pool_init(size, NULL);
        d->pool_size = size;
    }
    out = blank(d, sw, sh);
    if (!out)
        return NULL;
    if (key) {
        if (convert_keyed(d, frame, key, out, scaler) < 0)
            goto fail;
    } else {
        if (sws_scale_frame(d->sws, out, frame) < 0)
            goto fail;
        if (has_alpha(frame->format))
            premultiply(out);
    }
    if (!d->turned)
        return out;
    turned = blank(d, w, h);
    if (!turned)
        goto fail;
    turn_into(d, out, turned);
    av_frame_free(&out);
    return turned;
fail:
    av_frame_free(&out);
    return NULL;
}

/* ------------------------------------------------------------ decoding */
/* Whether FFmpeg has a decoder of a format that decodes by itself: not a
 * GPU's, and not its own `av1`, which only hands the work to one. */
static int ffmpeg_decodes(enum AVCodecID id)
{
    const AVCodec *codec;
    void *state = NULL;

    while ((codec = av_codec_iterate(&state))) {
        if (codec->id != id || !av_codec_is_decoder(codec))
            continue;
        if (codec->capabilities & (AV_CODEC_CAP_HARDWARE | AV_CODEC_CAP_HYBRID))
            continue;
        if (codec->id == AV_CODEC_ID_AV1 && !strcmp(codec->name, "av1"))
            continue;
        return 1;
    }
    return 0;
}

#ifdef SV_DAV1D
static void own_log(void *cookie, const char *format, va_list arguments)
{
    (void)cookie;
    av_vlog(NULL, AV_LOG_ERROR, format, arguments);
}

/* FFmpeg's name for a picture as dav1d lays it out, as FFmpeg's own
 * libdav1d decoder names it: `deep` is 0, 1 or 2 for 8, 10 or 12 bits. */
static enum AVPixelFormat own_format(int layout, int deep, int matrix, int primaries, int transfer)
{
    static const enum AVPixelFormat formats[4][3] = {
        [DAV1D_PIXEL_LAYOUT_I400] = {AV_PIX_FMT_GRAY8, AV_PIX_FMT_GRAY10, AV_PIX_FMT_GRAY12},
        [DAV1D_PIXEL_LAYOUT_I420] = {AV_PIX_FMT_YUV420P, AV_PIX_FMT_YUV420P10, AV_PIX_FMT_YUV420P12},
        [DAV1D_PIXEL_LAYOUT_I422] = {AV_PIX_FMT_YUV422P, AV_PIX_FMT_YUV422P10, AV_PIX_FMT_YUV422P12},
        [DAV1D_PIXEL_LAYOUT_I444] = {AV_PIX_FMT_YUV444P, AV_PIX_FMT_YUV444P10, AV_PIX_FMT_YUV444P12},
    };
    static const enum AVPixelFormat rgb[3] = {AV_PIX_FMT_GBRP, AV_PIX_FMT_GBRP10, AV_PIX_FMT_GBRP12};

    if (layout < 0 || layout > 3 || deep < 0 || deep > 2)
        return AV_PIX_FMT_NONE;
    if (layout == DAV1D_PIXEL_LAYOUT_I444 && matrix == DAV1D_MC_IDENTITY && primaries == DAV1D_COLOR_PRI_BT709
        && transfer == DAV1D_TRC_SRGB)
        return rgb[deep];
    return formats[layout][deep];
}

static void own_release(void *opaque, uint8_t *data)
{
    Dav1dPicture *picture = opaque;
    (void)data;
    dav1d_picture_unref(picture);
    free(picture);
}

/* dav1d's picture as a frame, which then holds it: nothing is copied. */
static int own_frame(Dav1dPicture *picture, AVFrame *frame)
{
    const Dav1dSequenceHeader *sequence = picture->seq_hdr;
    Dav1dPicture *kept = malloc(sizeof(*kept));

    if (kept) {
        *kept = *picture;
        frame->buf[0] = av_buffer_create(NULL, 0, own_release, kept, AV_BUFFER_FLAG_READONLY);
    }
    if (!kept || !frame->buf[0]) {
        dav1d_picture_unref(picture);
        free(kept);
        return AVERROR(ENOMEM);
    }
    frame->data[0] = kept->data[0];
    frame->data[1] = kept->data[1];
    frame->data[2] = kept->data[2];
    frame->linesize[0] = (int)kept->stride[0];
    frame->linesize[1] = frame->linesize[2] = (int)kept->stride[1];
    frame->width = kept->p.w;
    frame->height = kept->p.h;
    frame->format = own_format(kept->p.layout, kept->p.bpc > 10 ? 2 : kept->p.bpc > 8 ? 1 : 0,
                               sequence ? (int)sequence->mtrx : -1, sequence ? (int)sequence->pri : -1,
                               sequence ? (int)sequence->trc : -1);
    if (sequence) {
        /* dav1d's numbers for these are the standard's, as FFmpeg's are. */
        frame->colorspace = (enum AVColorSpace)sequence->mtrx;
        frame->color_primaries = (enum AVColorPrimaries)sequence->pri;
        frame->color_trc = (enum AVColorTransferCharacteristic)sequence->trc;
        frame->color_range = sequence->color_range ? AVCOL_RANGE_JPEG : AVCOL_RANGE_MPEG;
        frame->chroma_location = sequence->chr == DAV1D_CHR_VERTICAL ? AVCHROMA_LOC_LEFT
            : sequence->chr == DAV1D_CHR_COLOCATED ? AVCHROMA_LOC_TOPLEFT : AVCHROMA_LOC_UNSPECIFIED;
    }
    frame->pts = frame->best_effort_timestamp = kept->m.timestamp;
    return frame->format == AV_PIX_FMT_NONE ? AVERROR_INVALIDDATA : 0;
}

static int own_open(SvDecoder *d, int threads)
{
    Dav1dSettings settings;

    dav1d_default_settings(&settings);
    settings.n_threads = threads > 0 ? (threads > 64 ? 64 : threads) : 0;
    settings.all_layers = 0;        /* the picture to show, as FFmpeg has it */
    settings.logger.cookie = NULL;
    settings.logger.callback = own_log;
    if (dav1d_open(&d->dav1d, &settings) < 0) {
        d->dav1d = NULL;
        return AVERROR(ENOMEM);
    }
    /* What the file's header says of the picture, where FFmpeg did not
     * read it (the four bytes of an MP4's or a Matroska's come first). */
    if (d->codec->pix_fmt == AV_PIX_FMT_NONE && d->codec->extradata_size > 4) {
        Dav1dSequenceHeader sequence;
        const int skip = (d->codec->extradata[0] & 0x80) ? 4 : 0;
        if (!dav1d_parse_sequence_header(&sequence, d->codec->extradata + skip,
                                         (size_t)(d->codec->extradata_size - skip)))
            d->codec->pix_fmt = own_format(sequence.layout, sequence.hbd, sequence.mtrx, sequence.pri, sequence.trc);
    }
    return 0;
}

/* next_frame, with dav1d. A packet is sent before a picture is asked for,
 * each time: asked twice with nothing sent in between, dav1d takes the
 * file to be at its end and waits for every frame it has in hand, one
 * thread's worth of work at a time. That is how its last pictures are got
 * at the file's end, and only there. */
static int own_next(SvDecoder *d, AVFrame *frame)
{
    int errors = 0, emptied = 0;

    for (;;) {
        Dav1dPicture picture;
        int ret, sent = 0;

        /* The picture's next packet, when dav1d has taken the one before. */
        while (!d->dav1d_data.sz && !d->draining) {
            if (av_read_frame(d->format, d->packet) < 0) {
                d->draining = 1;
                break;
            }
            if (d->packet->stream_index == d->index && d->packet->size > 0) {
                uint8_t *room = dav1d_data_create(&d->dav1d_data, (size_t)d->packet->size);
                if (room) {
                    memcpy(room, d->packet->data, (size_t)d->packet->size);
                    d->dav1d_data.m.timestamp = d->packet->pts != AV_NOPTS_VALUE ? d->packet->pts : d->packet->dts;
                    d->dav1d_data.m.duration = d->packet->duration;
                    d->dav1d_data.m.offset = d->packet->pos;
                }
            }
            av_packet_unref(d->packet);
        }
        if (d->dav1d_data.sz) {
            /* EAGAIN: it wants a picture taken first, and keeps the packet. */
            ret = dav1d_send_data(d->dav1d, &d->dav1d_data);
            sent = ret >= 0;
            if (ret < 0 && ret != DAV1D_ERR(EAGAIN)) {
                dav1d_data_unref(&d->dav1d_data);
                if (++errors > 64)
                    return AVERROR_INVALIDDATA;
            }
        }
        memset(&picture, 0, sizeof(picture));
        ret = dav1d_get_picture(d->dav1d, &picture);
        if (ret == 0)
            return own_frame(&picture, frame);
        if (ret != DAV1D_ERR(EAGAIN)) {
            if (++errors > 64)
                return AVERROR_INVALIDDATA;
            continue;
        }
        if (d->draining && !d->dav1d_data.sz) {
            /* The file's end: what dav1d still holds comes from the second
             * time it is asked, and it has no more when that gives none. */
            if (emptied)
                return AVERROR_EOF;
            emptied = 1;
        } else if (!sent && ++errors > 64) {
            /* Neither a packet taken nor a picture given: not for ever. */
            return AVERROR_INVALIDDATA;
        }
    }
}
#endif

static int next_frame(SvDecoder *d, AVFrame *frame)
{
    int errors = 0;
#ifdef SV_DAV1D
    if (d->dav1d)
        return own_next(d, frame);
#endif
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
#ifdef SV_DAV1D
    if (d->dav1d) {
        dav1d_data_unref(&d->dav1d_data);
        dav1d_flush(d->dav1d);
    } else
#endif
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

/* `frame` kept as decoded, for another key to be tried on it: one of a key
 * now on, no larger than LARGEST_RAW (a decoder holds a score of them). */
enum { LARGEST_RAW = 2560 * 1440 };

static AVFrame *kept_raw(const AVFrame *frame, int key_on)
{
    return key_on && (int64_t)frame->width * frame->height <= LARGEST_RAW ? av_frame_clone(frame) : NULL;
}

/* The frames held back while skipping, and `last` (or none, at the file's
 * end), converted and kept. Called with the lock held; converts without it. */
static void finish_skip(SvDecoder *d, AVFrame *last, int64_t last_pts)
{
    int n = d->ring_count, w = d->out_w, h = d->out_h, scaler = d->scaler;
    int key_on = d->key_on, key_number = d->key_number;
    SvKey key = d->key;
    AVFrame *images[66], *raws[66];
    int64_t times[66];

    pthread_mutex_unlock(&d->lock);
    for (int i = 0; i < n; i++) {
        times[i] = frame_time(d, d->ring[i]);
        images[i] = convert(d, d->ring[i], w, h, scaler, key_on ? &key : NULL);
        raws[i] = kept_raw(d->ring[i], key_on);
    }
    if (last) {
        times[n] = last_pts;
        images[n] = convert(d, last, w, h, scaler, key_on ? &key : NULL);
        raws[n] = kept_raw(last, key_on);
    }
    pthread_mutex_lock(&d->lock);
    for (int i = 0; i < n + (last ? 1 : 0); i++) {
        push_slot(d, times[i], images[i], raws[i], key_number);
        d->stats[2]++;
    }
    clear_ring(d);
    d->skipping = 0;
}

/* The key was changed: one of the frames kept is made again with it, the
 * one asked for first, then those after it, then those before. Called with
 * the lock held; converts without it. (Only the decoding thread, this one,
 * puts slots in or takes them out.) */
static void rekey(SvDecoder *d)
{
    int first = FFMAX(0, find_slot(d, clamp_time(d, d->wanted))), at = -1;
    int w = d->out_w, h = d->out_h, scaler = d->scaler, key_on = d->key_on, number = d->key_number;
    SvKey key = d->key;
    AVFrame *image;

    for (int i = 0; i < d->count && at < 0; i++) {
        int slot = (first + i) % d->count;
        if (d->slots[slot].key != number)
            at = slot;
    }
    if (at < 0) {
        d->rekey = 0;
        return;
    }
    if (!d->slots[at].raw) {
        /* Not kept as it was decoded: decoded again. */
        d->rekey = 0;
        d->resized = d->ask = 1;
        return;
    }
    pthread_mutex_unlock(&d->lock);
    image = convert(d, d->slots[at].raw, w, h, scaler, key_on ? &key : NULL);
    pthread_mutex_lock(&d->lock);
    d->stats[2]++;
    if (!image) {
        d->failed = 1;
    } else {
        av_frame_free(&d->slots[at].image);
        d->slots[at].image = image;
        d->slots[at].key = number;
    }
    pthread_cond_broadcast(&d->came);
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
        if (d->rekey && !d->failed && !d->resized) {
            rekey(d);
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
            if (d->after_seek) {
                /* Not one frame from where the seek landed to the file's
                 * end. From its start, the picture cannot be decoded
                 * (asked again, it would be sought again, for ever);
                 * from anywhere else, it may be what is there that
                 * cannot: from further back. */
                if (d->seek_at_start) {
                    d->failed = 1;
                    pthread_cond_broadcast(&d->came);
                    continue;
                }
                int64_t goal = clamp_time(d, d->wanted);
                d->retry_back = d->retry_back ? d->retry_back * 2 : 1000000;
                d->stats[3]++;
                pthread_mutex_unlock(&d->lock);
                do_seek(d, goal, goal - d->retry_back);
                pthread_mutex_lock(&d->lock);
                continue;
            }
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
            int w = d->out_w, h = d->out_h, scaler = d->scaler, key_on = d->key_on, number = d->key_number;
            SvKey key = d->key;
            AVFrame *image, *raw;
            pthread_mutex_unlock(&d->lock);
            image = convert(d, frame, w, h, scaler, key_on ? &key : NULL);
            raw = kept_raw(frame, key_on);
            pthread_mutex_lock(&d->lock);
            push_slot(d, pts, image, raw, number);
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
#ifdef SV_DAV1D
    /* (Written once; whoever reads it meanwhile reads the same letters.) */
    static char said[96];
    if (!said[0])
        snprintf(said, sizeof(said), "c " LIBAVCODEC_IDENT " dav1d %s", dav1d_version());
    return said;
#else
    return "c " LIBAVCODEC_IDENT;
#endif
}

/* The libavcodec found when the library was loaded: the one above is the
 * one it was built with, and a package has to have brought the same. */
SV_API unsigned sv_linked(void)
{
    return avcodec_version();
}

/* Whether a format, named as FFmpeg names it ("av1", "h264"), is decoded
 * here with no GPU's help: 1, 0 when FFmpeg's only decoders of it hand the
 * work to a GPU, which the engine does not, and -1 for a name it does not
 * know. FFmpeg's own AV1 decoder is of that kind (the ones that decode are
 * libdav1d and libaom), and PySide6's FFmpeg has no other: there an AV1
 * video opens and then shows nothing, unless dav1d is in this library
 * (SV_DAV1D). */
SV_API int sv_decodes(const char *name)
{
    const AVCodecDescriptor *format = name ? avcodec_descriptor_get_by_name(name) : NULL;

    if (!format)
        return -1;
#ifdef SV_DAV1D
    if (format->id == AV_CODEC_ID_AV1)
        return 1;
#endif
    return ffmpeg_decodes(format->id);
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
    sws_freeContext(d->to_planes.sws);
    sws_freeContext(d->to_size.sws);
    av_frame_free(&d->planes);
    av_frame_free(&d->keyed);
    av_buffer_pool_uninit(&d->pool);
    av_packet_free(&d->packet);
#ifdef SV_DAV1D
    /* Its pictures were let go with the frames above. */
    dav1d_data_unref(&d->dav1d_data);
    if (d->dav1d)
        dav1d_close(&d->dav1d);
#endif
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
    int ret, own = 0;

    if (!d)
        return NULL;
    d->colors = colors;
    ret = avformat_open_input(&d->format, path, NULL, NULL);
    if (ret >= 0)
        ret = avformat_find_stream_info(d->format, NULL);
    if (ret >= 0)
        ret = d->index = av_find_best_stream(d->format, AVMEDIA_TYPE_VIDEO, -1, -1, &codec, 0);
#ifdef SV_DAV1D
    /* AV1 with dav1d: where FFmpeg has no decoder of its own for it, or
     * asked for by name. */
    if (ret >= 0 && d->format->streams[d->index]->codecpar->codec_id == AV_CODEC_ID_AV1)
        own = decoder_name && *decoder_name ? !strcmp(decoder_name, "dav1d") : !ffmpeg_decodes(AV_CODEC_ID_AV1);
#endif
    if (ret >= 0 && decoder_name && *decoder_name && !own) {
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
        d->codec = avcodec_alloc_context3(own ? NULL : codec);
        ret = d->codec ? avcodec_parameters_to_context(d->codec, d->stream->codecpar) : AVERROR(ENOMEM);
    }
#ifdef SV_DAV1D
    /* (FFmpeg's decoder is then not opened: its context only holds what
     * the file says of the picture.) */
    if (ret >= 0 && own)
        ret = own_open(d, threads);
#endif
    if (ret >= 0 && !own) {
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
    read_turn(d);
    d->out_w = d->transposed ? d->codec->height : d->codec->width;
    d->out_h = d->transposed ? d->codec->width : d->codec->height;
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
    info->transposed = d->transposed;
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

/* Frames come keyed by `key` from now on (NULL: as they are). Those kept
 * are made again from what they were decoded to, the one shown first, so a
 * control being dragged shows at once. */
SV_API int sv_set_key(SvDecoder *d, const SvKey *key)
{
    pthread_mutex_lock(&d->lock);
    if ((key != NULL) != d->key_on || (key && memcmp(key, &d->key, sizeof(*key)))) {
        d->key_on = key != NULL;
        if (key)
            d->key = *key;
        d->key_number++;
        d->rekey = 1;
        pthread_cond_broadcast(&d->wake);
    }
    pthread_mutex_unlock(&d->lock);
    return 0;
}

/* Slot i as frames are asked for now: their size, and their key. */
static int current(const SvDecoder *d, int i)
{
    return i >= 0 && d->slots[i].image->width == d->out_w && d->slots[i].image->height == d->out_h
        && d->slots[i].key == d->key_number;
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
        if (current(d, i)) {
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

/* Whether the frame showing at `time_us` is decoded, at the size frames
 * come now. Nothing is asked: the decoder goes on with what it was at. */
SV_API int sv_has(SvDecoder *d, int64_t time_us)
{
    int i, has;

    pthread_mutex_lock(&d->lock);
    i = d->resized ? -1 : find_slot(d, clamp_time(d, time_us));
    has = current(d, i);
    pthread_mutex_unlock(&d->lock);
    return has;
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
static void blend_through(uint8_t *dst, int dw, int dh, int dstride, const uint8_t *src, int sw, int sh,
                          int sstride, double x, double y, double w, double h, unsigned amount,
                          const uint8_t *mask, int mstride)
{
    int px0, px1, py0, py1, n;
    int32_t *left, *right;
    uint16_t *across, *cover;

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
        const uint8_t *through = mask ? mask + (size_t)py * mstride + px0 : NULL;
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

            if (through) {
                unsigned much = through[i];
                if (!much)
                    continue;
                part = (part * (much + (much >> 7))) >> 8;
            }
            if (amount < 256)
                part = (part * amount) >> 8;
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

SV_API void sv_blend_scaled(uint8_t *dst, int dw, int dh, int dstride, const uint8_t *src, int sw, int sh,
                            int sstride, double x, double y, double w, double h)
{
    if (w <= 0 || h <= 0 || sw <= 0 || sh <= 0)
        return;
    if (x == (int)x && y == (int)y && w == sw && h == sh) {
        sv_blend(dst, dw, dh, dstride, src, sw, sh, sstride, (int)x, (int)y);
        return;
    }
    blend_through(dst, dw, dh, dstride, src, sw, sh, sstride, x, y, w, h, 256, NULL, 0);
}

/* The same, as much of the picture as `amount` says (0 to 256: a layer
 * that fades) and, where `mask` is given, as its selection lets through:
 * a byte a pixel of `dst`, 0 to 255, `mstride` bytes a row (a layer laid
 * through its mask). */
SV_API void sv_blend_through(uint8_t *dst, int dw, int dh, int dstride, const uint8_t *src, int sw, int sh,
                             int sstride, double x, double y, double w, double h, int amount,
                             const uint8_t *mask, int mstride)
{
    if (w <= 0 || h <= 0 || sw <= 0 || sh <= 0 || amount <= 0)
        return;
    if (amount >= 256 && !mask) {
        sv_blend_scaled(dst, dw, dh, dstride, src, sw, sh, sstride, x, y, w, h);
        return;
    }
    blend_through(dst, dw, dh, dstride, src, sw, sh, sstride, x, y, w, h, amount > 256 ? 256 : (unsigned)amount,
                  mask, mstride);
}

/* -------------------------------------------------------- on the frame */
/* Subtitld's own effects, worked out on the frame itself as it is made:
 * a selection's soft edge, a blur, a pixelate. No picture of them is kept
 * anywhere: a change shows on the very next frame.
 *
 * A blur is three box blurs, one after the other, which is a Gaussian
 * near enough and costs the same whatever its reach. They run on 16-bit
 * values, six bits below the byte, so that nothing is lost between them. */
#define FINE 6
#define MOST_REACH 4096
#define LARGE 150000        /* pixels of a rectangle blurred: past it, speed before the last level */

static int row_empty(const uint8_t *row, int n)
{
    int i = 0;
    uint64_t v;

    for (; i + 8 <= n; i += 8) {
        memcpy(&v, row + i, 8);
        if (v)
            return 0;
    }
    for (; i < n; i++)
        if (row[i])
            return 0;
    return 1;
}

/* Where a selection (`grey`, a byte a pixel) is other than nothing: x, y,
 * w, h into `out`. 0 when it is nothing anywhere. */
SV_API int sv_bounds(const uint8_t *grey, int width, int height, int stride, int *out)
{
    int x0 = width, x1 = -1, y0 = -1, y1 = -1;

    for (int y = 0; y < height; y++) {
        const uint8_t *row = grey + (size_t)y * stride;
        int first = 0, last = width - 1;

        if (row_empty(row, width))
            continue;
        while (!row[first])
            first++;
        while (!row[last])
            last--;
        if (y0 < 0)
            y0 = y;
        y1 = y;
        if (first < x0)
            x0 = first;
        if (last > x1)
            x1 = last;
    }
    if (y0 < 0) {
        out[0] = out[1] = out[2] = out[3] = 0;
        return 0;
    }
    out[0] = x0;
    out[1] = y0;
    out[2] = x1 - x0 + 1;
    out[3] = y1 - y0 + 1;
    return 1;
}

/* A box blur along the rows of `in` (w by h, c values a pixel) into
 * `out`: the 2r+1 values around each, and `alpha` (of 256) of the one
 * beyond them at each end, so that its reach need not be a whole number
 * of pixels; the edges held. The sums are whole numbers, exact; a box is
 * weighed in floats, which lose nothing that shows (a value is 14 bits). */
static void box_across(const uint16_t *in, uint16_t *out, int w, int h, int c, int r, unsigned alpha)
{
    float whole = (float)(2 * r + 1) + alpha / 128.0f, each = 1.0f / whole, ends = alpha / 256.0f / whole;
    /* From `inner` to `outer`, nothing a pixel takes is past an edge. */
    int inner = r + 1 < w ? r + 1 : w, outer = w - r - 1;

    for (int y = 0; y < h; y++) {
        const uint16_t *a = in + (size_t)y * w * c;
        uint16_t *o = out + (size_t)y * w * c;

        for (int k = 0; k < c; k++) {
            uint32_t sum = 0;
            int x = 0;

            for (int i = -r; i <= r; i++)
                sum += a[(size_t)(i < 0 ? 0 : i >= w ? w - 1 : i) * c + k];
            while (x < w) {
                if (x == inner && outer > x) {
                    const uint16_t *last = a + (size_t)(x - r - 1) * c + k, *gone = last + c;
                    const uint16_t *next = a + (size_t)(x + r + 1) * c + k;
                    uint16_t *put = o + (size_t)x * c + k;

                    for (; x < outer; x++, last += c, gone += c, next += c, put += c) {
                        *put = (uint16_t)((float)sum * each + (float)((uint32_t)*next + *last) * ends + 0.5f);
                        sum += *next;
                        sum -= *gone;
                    }
                    continue;
                }
                {
                    int after = x + r + 1, first = x - r, before = first - 1;
                    uint32_t next = a[(size_t)(after >= w ? w - 1 : after) * c + k];
                    uint32_t last = a[(size_t)(before < 0 ? 0 : before) * c + k];

                    o[(size_t)x * c + k] = (uint16_t)((float)sum * each + (float)(next + last) * ends + 0.5f);
                    sum += next;
                    sum -= a[(size_t)(first < 0 ? 0 : first) * c + k];
                    x++;
                }
            }
        }
    }
}

/* The same down the columns, a row at a time (`sums`: room for a row). */
static void box_down(const uint16_t *in, uint16_t *out, int w, int h, int c, int r, unsigned alpha, uint32_t *sums)
{
    float whole = (float)(2 * r + 1) + alpha / 128.0f, each = 1.0f / whole, ends = alpha / 256.0f / whole;
    size_t line = (size_t)w * c;

    memset(sums, 0, line * sizeof(*sums));
    for (int i = -r; i <= r; i++) {
        const uint16_t *a = in + (size_t)(i < 0 ? 0 : i >= h ? h - 1 : i) * line;

        for (size_t j = 0; j < line; j++)
            sums[j] += a[j];
    }
    for (int y = 0; y < h; y++) {
        int after = y + r + 1, first = y - r, before = first - 1;
        const uint16_t *restrict next = in + (size_t)(after >= h ? h - 1 : after) * line;
        const uint16_t *restrict last = in + (size_t)(before < 0 ? 0 : before) * line;
        const uint16_t *restrict gone = in + (size_t)(first < 0 ? 0 : first) * line;
        uint16_t *restrict o = out + (size_t)y * line;
        uint32_t *restrict total = sums;

        for (size_t j = 0; j < line; j++) {
            o[j] = (uint16_t)((float)total[j] * each + (float)((uint32_t)next[j] + last[j]) * ends + 0.5f);
            total[j] += next[j];
            total[j] -= gone[j];
        }
    }
}

/* Three box blurs of `a` (w by h, c values a pixel), of half-widths r[]
 * and ends alpha[] (see box_across; both 0: none), each along the rows
 * and down the columns; `b` and `sums` are room for them. What comes of
 * it is in `a`. */
static void boxes(uint16_t *a, uint16_t *b, uint32_t *sums, int w, int h, int c, const int *r,
                  const unsigned *alpha)
{
    for (int pass = 0; pass < 3; pass++) {
        if (r[pass] <= 0 && !alpha[pass])
            continue;
        box_across(a, b, w, h, c, r[pass], alpha[pass]);
        box_down(b, a, w, h, c, r[pass], alpha[pass], sums);
    }
}

/* How far three such blurs reach, in pixels. */
static int boxes_reach(const int *r, const unsigned *alpha)
{
    int reach = 0;

    for (int pass = 0; pass < 3; pass++)
        reach += r[pass] + (alpha[pass] ? 1 : 0);
    return reach;
}

/* A square root, without the maths library (Haiku has none of its own
 * to link, and nothing else here needs one). */
static double root(double value)
{
    double found = value > 1 ? value : 1;

    if (!(value > 0))
        return 0;
    for (int i = 0; i < 60; i++) {
        double next = (found + value / found) / 2;

        if (next == found)
            break;
        found = next;
    }
    return found;
}

/* The box blur which, done three times, makes a Gaussian of `sigma`: the
 * widest whole box that does not blur more than a third of it, and as
 * much of the next value at each end as makes up the rest. */
static void gauss_boxes(double sigma, int *r, unsigned *alpha)
{
    double each = sigma * sigma / 3, rest, room, more;
    int radius = 0;
    unsigned end;

    while (radius < MOST_REACH && (radius + 1) * (radius + 2.0) / 3 <= each)
        radius++;
    rest = each * (2 * radius + 1) - radius * (radius + 1.0) * (2 * radius + 1) / 3;
    room = 2 * ((radius + 1.0) * (radius + 1.0) - each);
    more = room > 0 && rest > 0 ? rest / room : 0;
    end = more >= 1 ? 255 : (unsigned)(more * 256 + 0.5);
    if (end > 255)
        end = 255;
    for (int i = 0; i < 3; i++) {
        r[i] = radius;
        alpha[i] = end;
    }
}

/* A selection softened where it stands: see sv_soften and sv_soften_by. */
static int soften(uint8_t *grey, int width, int height, int stride, const int *r, const unsigned *alpha)
{
    int box[4], reach = boxes_reach(r, alpha), x0, y0, x1, y1, w, h;
    uint16_t *a, *b;
    uint32_t *sums;

    if (!reach || width <= 0 || height <= 0 || !sv_bounds(grey, width, height, stride, box))
        return 0;
    x0 = box[0] - reach - 1 < 0 ? 0 : box[0] - reach - 1;
    y0 = box[1] - reach - 1 < 0 ? 0 : box[1] - reach - 1;
    x1 = box[0] + box[2] + reach + 1 > width ? width : box[0] + box[2] + reach + 1;
    y1 = box[1] + box[3] + reach + 1 > height ? height : box[1] + box[3] + reach + 1;
    w = x1 - x0;
    h = y1 - y0;
    a = malloc(sizeof(*a) * w * h);
    b = malloc(sizeof(*b) * w * h);
    sums = malloc(sizeof(*sums) * w);
    if (!a || !b || !sums) {
        free(a);
        free(b);
        free(sums);
        return -1;
    }
    for (int y = 0; y < h; y++) {
        const uint8_t *row = grey + (size_t)(y0 + y) * stride + x0;
        uint16_t *o = a + (size_t)y * w;

        for (int x = 0; x < w; x++)
            o[x] = (uint16_t)(row[x] << FINE);
    }
    boxes(a, b, sums, w, h, 1, r, alpha);
    for (int y = 0; y < h; y++) {
        uint8_t *row = grey + (size_t)(y0 + y) * stride + x0;
        const uint16_t *o = a + (size_t)y * w;

        for (int x = 0; x < w; x++)
            row[x] = (uint8_t)((o[x] + (1 << (FINE - 1))) >> FINE);
    }
    free(a);
    free(b);
    free(sums);
    return 0;
}

/* A selection (`grey`, a byte a pixel) with its edge made soft, where it
 * stands: three box blurs of half-widths r1, r2, r3 (0: none), the edges
 * of the picture held. Only where the selection and the blurs' reach are
 * is worked on. 0, or -1 with no memory for it. */
SV_API int sv_soften(uint8_t *grey, int width, int height, int stride, int r1, int r2, int r3)
{
    int r[3] = {r1, r2, r3};
    unsigned alpha[3] = {0, 0, 0};

    for (int i = 0; i < 3; i++) {
        if (r[i] < 0)
            r[i] = 0;
        if (r[i] > MOST_REACH)
            r[i] = MOST_REACH;
    }
    return soften(grey, width, height, stride, r, alpha);
}

/* The same by a Gaussian of `sigma` pixels. */
SV_API int sv_soften_by(uint8_t *grey, int width, int height, int stride, double sigma)
{
    int r[3];
    unsigned alpha[3];

    if (!(sigma > 0))
        return 0;
    gauss_boxes(sigma > MOST_REACH ? MOST_REACH : sigma, r, alpha);
    return soften(grey, width, height, stride, r, alpha);
}

/* A place in a selection is counted in 65536ths of a pixel, with this
 * many pixels added so that one left of it or above it still counts up. */
#define PLACE_ROOM (1 << 20)
#define PLACE_FAR 32768.0       /* pixels of the selection a pixel of the picture: past it, nothing of it shows */

/* A place as counted, or -1 where it is too far to count (or no number). */
static int64_t place_of(double place)
{
    if (!(place > -(PLACE_ROOM / 2) && place < PLACE_ROOM * 512.0))
        return -1;
    return (int64_t)((place + PLACE_ROOM) * 65536.0 + 0.5);
}

/* sv_place for a selection that is moved and sized, not turned: across,
 * every row is alike (which two of the selection's pixels each pixel is
 * between, worked out once), and down, a row is between two of the
 * selection's rows, made into one first. 0, or -1 with no memory for it
 * (nothing is written then). */
static int place_straight(const uint8_t *from, int fw, int fh, int fstride, uint8_t *into, int stride,
                          const double *matrix, int x, int y, int w, int h, int64_t du)
{
    /* `row`: a row of the selection, with nothing before its first pixel
     * and after its last (so its pixel c is row[c + 1]), 256 times over. */
    uint16_t *row = calloc((size_t)fw + 2, sizeof(*row)), *fx = malloc(sizeof(*fx) * w);
    int32_t *left = malloc(sizeof(*left) * w);
    int first = w, end = 0, low = fw + 1, high = 0;
    int64_t u = place_of(matrix[0] * (x + 0.5) + matrix[4] + 0.5);

    if (!row || !fx || !left) {
        free(row);
        free(fx);
        free(left);
        return -1;
    }
    for (int i = 0; i < w && u >= 0; i++, u += du) {
        int64_t right = (u >> 16) - PLACE_ROOM;

        left[i] = -1;
        if (right < 0 || right > fw)
            continue;
        /* Between the selection's pixels right - 1 and right: row[right] and the next. */
        left[i] = (int32_t)right;
        fx[i] = (uint16_t)((u >> 8) & 255);
        if (i < first)
            first = i;
        end = i + 1;
        if (right < low)
            low = (int)right;
        if (right + 1 > high)
            high = (int)right + 1;
    }
    if (low < 1)
        low = 1;
    if (high > fw)
        high = fw;
    for (int py = y; py < y + h && first < end; py++) {
        int64_t v = place_of(matrix[3] * (py + 0.5) + matrix[5] + 0.5), lower;
        const uint8_t *above, *below;
        uint8_t *o = into + (size_t)py * stride + x;
        unsigned fv;

        if (v < 0)
            continue;
        lower = (v >> 16) - PLACE_ROOM;
        if (lower < 0 || lower > fh)
            continue;
        fv = (unsigned)(v >> 8) & 255;
        above = lower >= 1 ? from + (size_t)(lower - 1) * fstride : NULL;
        below = lower < fh ? from + (size_t)lower * fstride : NULL;
        if (above && below)
            for (int k = low; k <= high; k++)
                row[k] = (uint16_t)(above[k - 1] * (256 - fv) + below[k - 1] * fv);
        else if (above)
            for (int k = low; k <= high; k++)
                row[k] = (uint16_t)(above[k - 1] * (256 - fv));
        else
            for (int k = low; k <= high; k++)
                row[k] = (uint16_t)(below[k - 1] * fv);
        if (du == 65536) {
            /* Each pixel a pixel on from the last: as far between two everywhere. */
            const uint16_t *at = row + left[first] - first;
            unsigned f = fx[first];

            for (int i = first; i < end; i++)
                o[i] = (uint8_t)(((uint32_t)at[i] * (256 - f) + (uint32_t)at[i + 1] * f + 32768) >> 16);
        } else {
            for (int i = first; i < end; i++) {
                int k = left[i];

                if (k >= 0)
                    o[i] = (uint8_t)(((uint32_t)row[k] * (256 - fx[i]) + (uint32_t)row[k + 1] * fx[i] + 32768) >> 16);
            }
        }
    }
    free(row);
    free(fx);
    free(left);
    return 0;
}

/* A selection (`from`, a byte a pixel, fw by fh) carried onto a picture's
 * own (`into`, a byte a pixel, width by height: all of it is written
 * here). A pixel of the rectangle x, y, w, h is what the selection is at
 * the place `matrix` takes its middle to (across: m[0] X + m[2] Y + m[4],
 * down: m[1] X + m[3] Y + m[5], for the middle X, Y of the pixel), between
 * the four of its pixels nearest that, and nothing past its edges: moved,
 * sized and turned in one go. Then `amount` of it (0 to 256), inside out
 * first where `invert` says so. Around the rectangle the picture is what
 * nothing of the selection makes it. `bounds` (when given) gets where the
 * picture is other than nothing: x, y, w, h. 1 when it is anything, 0
 * when nothing, -1 for sizes that cannot be. */
SV_API int sv_place(const uint8_t *from, int fw, int fh, int fstride, uint8_t *into, int width, int height,
                    int stride, const double *matrix, int x, int y, int w, int h, int amount, int invert,
                    int *bounds)
{
    unsigned much = amount <= 0 ? 0 : amount > 256 ? 256 : (unsigned)amount;
    uint8_t around = invert ? (uint8_t)((255 * much + 128) >> 8) : 0;
    double across_by = matrix[0] < 0 ? -matrix[0] : matrix[0], down_by = matrix[1] < 0 ? -matrix[1] : matrix[1];
    int box[4] = {0, 0, 0, 0}, any;

    if (width <= 0 || height <= 0 || fw <= 0 || fh <= 0)
        return -1;
    for (int row = 0; row < height; row++)
        memset(into + (size_t)row * stride, around, (size_t)width);
    if (x < 0) {
        w += x;
        x = 0;
    }
    if (y < 0) {
        h += y;
        y = 0;
    }
    if (w > width - x)
        w = width - x;
    if (h > height - y)
        h = height - y;
    if (w <= 0 || h <= 0)
        w = h = 0;
    if (around)
        for (int py = y; py < y + h; py++)
            memset(into + (size_t)py * stride + x, 0, (size_t)w);
    /* (a selection made so small that a pixel here is thousands of its own shows nothing) */
    if (w > 0 && across_by < PLACE_FAR && down_by < PLACE_FAR) {
        int64_t du = (int64_t)(matrix[0] * 65536.0 + (matrix[0] < 0 ? -0.5 : 0.5));
        int64_t dv = (int64_t)(matrix[1] * 65536.0 + (matrix[1] < 0 ? -0.5 : 0.5));

        if (matrix[1] != 0 || matrix[2] != 0
                || place_straight(from, fw, fh, fstride, into, stride, matrix, x, y, w, h, du) < 0) {
            for (int py = y; py < y + h; py++) {
                /* The place of the first pixel's middle, counted from the
                 * middle of the selection's first pixel; one more, so that
                 * the pixel left of a place is the place's whole part. */
                double X = x + 0.5, Y = py + 0.5;
                int64_t u = place_of(matrix[0] * X + matrix[2] * Y + matrix[4] + 0.5);
                int64_t v = place_of(matrix[1] * X + matrix[3] * Y + matrix[5] + 0.5);
                uint8_t *o = into + (size_t)py * stride + x;

                if (u < 0 || v < 0)
                    continue;
                for (int i = 0; i < w; i++, u += du, v += dv) {
                    /* The pixel right of the place, and below it: 0 to fw, 0 to fh where any of it shows. */
                    int64_t right = (u >> 16) - PLACE_ROOM, lower = (v >> 16) - PLACE_ROOM;
                    unsigned fu, fv;

                    if (right < 0 || right > fw || lower < 0 || lower > fh)
                        continue;
                    fu = (unsigned)(u >> 8) & 255;
                    fv = (unsigned)(v >> 8) & 255;
                    if (right >= 1 && right < fw && lower >= 1 && lower < fh) {
                        const uint8_t *above = from + (size_t)(lower - 1) * fstride + (right - 1);

                        o[i] = (uint8_t)(((above[0] * (256 - fu) + above[1] * fu) * (256 - fv)
                                          + (above[fstride] * (256 - fu) + above[fstride + 1] * fu) * fv + 32768) >> 16);
                    } else {
                        unsigned corner[4] = {0, 0, 0, 0};

                        if (lower >= 1) {
                            const uint8_t *above = from + (size_t)(lower - 1) * fstride;

                            if (right >= 1)
                                corner[0] = above[right - 1];
                            if (right < fw)
                                corner[1] = above[right];
                        }
                        if (lower < fh) {
                            const uint8_t *below = from + (size_t)lower * fstride;

                            if (right >= 1)
                                corner[2] = below[right - 1];
                            if (right < fw)
                                corner[3] = below[right];
                        }
                        o[i] = (uint8_t)(((corner[0] * (256 - fu) + corner[1] * fu) * (256 - fv)
                                          + (corner[2] * (256 - fu) + corner[3] * fu) * fv + 32768) >> 16);
                    }
                }
            }
        }
    }
    if (invert || much < 256)
        for (int py = y; py < y + h; py++) {
            uint8_t *o = into + (size_t)py * stride + x;

            for (int i = 0; i < w; i++)
                o[i] = (uint8_t)(((invert ? 255u - o[i] : o[i]) * much + 128) >> 8);
        }
    if (around) {
        /* Inside out: it is something all around the rectangle. */
        box[2] = width;
        box[3] = height;
        any = 1;
    } else if (w > 0) {
        any = sv_bounds(into + (size_t)y * stride + x, w, h, stride, box);
        if (any) {
            box[0] += x;
            box[1] += y;
        }
    } else
        any = 0;
    if (bounds)
        memcpy(bounds, box, sizeof(box));
    return any;
}

/* How much of an effect shows at a pixel, 0 to 256: `amount` of it, and
 * of that as much as the selection lets through there. */
static inline unsigned shows(unsigned amount, const uint8_t *through, int at)
{
    unsigned much;

    if (!through)
        return amount;
    much = through[at];
    return (amount * (much + (much >> 7))) >> 8;
}

#define HALVES 0x0080008000800080ULL

/* The picture in squares `side` pixels wide, each the mean of what it
 * covers. The squares are counted from the picture's corner, so they
 * stand still while the selection moves over them. */
static void pixelate(uint8_t *pixels, int width, int height, int stride, const uint8_t *mask, int mstride,
                     int x, int y, int w, int h, int side, unsigned amount)
{
    for (int by = y / side * side; by < y + h; by += side) {
        int bottom = by + side > height ? height : by + side;
        int py0 = by < y ? y : by, py1 = bottom > y + h ? y + h : bottom;

        for (int bx = x / side * side; bx < x + w; bx += side) {
            int right = bx + side > width ? width : bx + side;
            int px0 = bx < x ? x : bx, px1 = right > x + w ? x + w : right;
            uint32_t sum[3] = {0, 0, 0}, count = (uint32_t)(right - bx) * (uint32_t)(bottom - by), mean[3];

            if (mask) {
                int any = 0;

                for (int py = py0; py < py1 && !any; py++)
                    any = !row_empty(mask + (size_t)py * mstride + px0, px1 - px0);
                if (!any)
                    continue;
            }
            for (int py = by; py < bottom; py++) {
                const uint8_t *p = pixels + (size_t)py * stride + (size_t)bx * 4;

                for (int px = bx; px < right; px++, p += 4) {
                    sum[0] += p[0];
                    sum[1] += p[1];
                    sum[2] += p[2];
                }
            }
            for (int c = 0; c < 3; c++)
                mean[c] = (sum[c] + count / 2) / count;
            for (int py = py0; py < py1; py++) {
                uint8_t *o = pixels + (size_t)py * stride + (size_t)px0 * 4;
                const uint8_t *through = mask ? mask + (size_t)py * mstride : NULL;

                for (int px = px0; px < px1; px++, o += 4) {
                    unsigned much = shows(amount, through, px);

                    if (!much)
                        continue;
                    for (int c = 0; c < 3; c++)
                        o[c] = (uint8_t)((o[c] * (256 - much) + mean[c] * much + 128) >> 8);
                }
            }
        }
    }
}

/* Row `want` of the smaller picture (`small`, rw a row) spread along the
 * `w` pixels of the rectangle, each between the two of the row nearest it
 * (`left`, and how far between them, `fx`): one of the two rows kept in
 * `wide` (which of the smaller picture's each holds: `held`), made if it
 * is not there, in the room of the one that is not `other`. */
static const uint64_t *across(uint64_t *wide, int *held, int want, int other, const uint32_t *small, int rw,
                              const int32_t *left, const uint16_t *fx, int w)
{
    int slot = held[0] == want ? 0 : held[1] == want ? 1 : -1;

    if (slot < 0) {
        const uint32_t *row = small + (size_t)want * rw;
        uint64_t *o;

        slot = held[0] == other ? 1 : 0;
        o = wide + (size_t)slot * w;
        for (int i = 0; i < w; i++) {
            unsigned f = fx[i];

            o[i] = ((spread(row[left[i]]) * (256 - f) + spread(row[left[w + i]]) * f + HALVES) >> 8) & LANES;
        }
        held[slot] = want;
    }
    return wide + (size_t)slot * w;
}

/* The picture blurred by a Gaussian of `sigma` pixels. A wide blur is
 * worked out on the picture made smaller (by 2, 4 or 8: nothing so fine
 * is left in it to lose) and laid back between its pixels, so it costs
 * less the wider it is. The smaller picture's pixels are counted from the
 * picture's corner: they stand still while the selection moves. Past the
 * picture's edges it goes on as it is at them. */
static int blur(uint8_t *pixels, int width, int height, int stride, const uint8_t *mask, int mstride,
                int x, int y, int w, int h, double sigma, unsigned amount)
{
    /* Smaller by so much that the blur left to do there still reaches
     * two of its pixels: laid back, it is the Gaussian to a level or two.
     * A large rectangle goes a step further (one of its pixels), a few
     * levels off on fine stripes at worst and half the work or less: a
     * frame late is seen, that is not. */
    int large = (int64_t)w * h > LARGE;
    int by = sigma >= (large ? 8 : 16) ? 8 : sigma >= (large ? 4 : 8) ? 4 : sigma >= (large ? 2 : 4) ? 2 : 1;
    /* Making it smaller and laying it back blur a little themselves. */
    double rest = sigma * sigma - (by > 1 ? by * by / 4.0 : 0.0);
    int r[3], reach, gx0, gy0, rw, rh;
    unsigned alpha[3];
    uint16_t *a, *b, *fx;
    uint32_t *sums, *small;
    uint64_t *wide;
    int32_t *left;
    int held[2] = {-1, -1};

    gauss_boxes(root(rest > 0.01 ? rest : 0.01) / by, r, alpha);
    reach = boxes_reach(r, alpha) + 1;
    gx0 = x / by - 1 - reach;
    gy0 = y / by - 1 - reach;
    rw = (x + w - 1) / by + 2 + reach - gx0;
    rh = (y + h - 1) / by + 2 + reach - gy0;
    a = malloc(sizeof(*a) * 3 * rw * rh);
    b = malloc(sizeof(*b) * 3 * rw * rh);
    sums = malloc(sizeof(*sums) * 3 * rw);
    left = malloc(sizeof(*left) * 2 * w);
    fx = malloc(sizeof(*fx) * w);
    wide = malloc(sizeof(*wide) * 2 * w);
    if (!a || !b || !sums || !left || !fx || !wide) {
        free(a);
        free(b);
        free(sums);
        free(left);
        free(fx);
        free(wide);
        return -1;
    }
    /* The picture, smaller. Past its edges it is as it is at them, pixel
     * for pixel: a square that reaches over an edge takes the edge's own
     * pixels for what is beyond. */
    for (int gy = 0; gy < rh; gy++) {
        int top = (gy0 + gy) * by;
        uint16_t *o = a + (size_t)gy * rw * 3;

        for (int gx = 0; gx < rw; gx++, o += 3) {
            int first = (gx0 + gx) * by;
            uint64_t sum = 0;
            uint32_t p;

            if (by == 1 && first >= 0 && first < width && top >= 0 && top < height) {
                const uint8_t *one = pixels + (size_t)top * stride + (size_t)first * 4;

                o[0] = (uint16_t)(one[0] << FINE);
                o[1] = (uint16_t)(one[1] << FINE);
                o[2] = (uint16_t)(one[2] << FINE);
                continue;
            }
            if (first >= 0 && first + by <= width && top >= 0 && top + by <= height) {
                for (int py = top; py < top + by; py++) {
                    const uint8_t *row = pixels + (size_t)py * stride + (size_t)first * 4;

                    for (int px = first; px < first + by; px++, row += 4) {
                        memcpy(&p, row, 4);
                        sum += spread(p);
                    }
                }
            } else {
                for (int py = top; py < top + by; py++) {
                    const uint8_t *row = pixels + (size_t)(py < 0 ? 0 : py >= height ? height - 1 : py) * stride;

                    for (int px = first; px < first + by; px++) {
                        memcpy(&p, row + (size_t)(px < 0 ? 0 : px >= width ? width - 1 : px) * 4, 4);
                        sum += spread(p);
                    }
                }
            }
            /* by times by of them: 1, 4, 16 or 64. */
            for (int c = 0; c < 3; c++)
                o[c] = (uint16_t)(((((uint32_t)(sum >> (16 * c)) & 0xFFFF) << FINE) + by * by / 2) / (by * by));
        }
    }
    boxes(a, b, sums, rw, rh, 3, r, alpha);
    /* As pixels again, a byte a colour (in `b`'s room). */
    small = (uint32_t *)b;
    for (size_t i = 0; i < (size_t)rw * rh; i++) {
        const uint16_t *o = a + i * 3;

        small[i] = 0xFF000000u | (uint32_t)((o[0] + (1 << (FINE - 1))) >> FINE)
            | (uint32_t)((o[1] + (1 << (FINE - 1))) >> FINE) << 8
            | (uint32_t)((o[2] + (1 << (FINE - 1))) >> FINE) << 16;
    }
    /* Laid back: each pixel between the four of the smaller picture
     * nearest it. A row of the smaller picture is spread along the
     * rectangle once (`across`), and each row of the rectangle is then
     * between two of those: the smaller the picture, the more of them
     * share a row. */
    for (int i = 0; i < w; i++) {
        double u = (x + i + 0.5) / by - 0.5 - gx0;
        int whole;

        if (u < 0)
            u = 0;
        if (u > rw - 1)
            u = rw - 1;
        whole = (int)u;
        left[i] = whole;
        left[w + i] = whole + 1 < rw ? whole + 1 : whole;
        fx[i] = (uint16_t)((u - whole) * 256 + 0.5);
    }
    for (int py = y; py < y + h; py++) {
        double v = (py + 0.5) / by - 0.5 - gy0;
        const uint8_t *through = mask ? mask + (size_t)py * mstride + x : NULL;
        const uint64_t *top, *bottom;
        uint8_t *o = pixels + (size_t)py * stride + (size_t)x * 4;
        unsigned lower;
        int whole, below;

        if (through && row_empty(through, w))
            continue;
        if (v < 0)
            v = 0;
        if (v > rh - 1)
            v = rh - 1;
        whole = (int)v;
        lower = (unsigned)((v - whole) * 256 + 0.5);
        below = whole + 1 < rh ? whole + 1 : whole;
        top = across(wide, held, whole, below, small, rw, left, fx, w);
        bottom = across(wide, held, below, whole, small, rw, left, fx, w);
        for (int i = 0; i < w; i++, o += 4) {
            unsigned much = shows(amount, through, i);
            uint64_t mix;
            uint32_t under;

            if (!much)
                continue;
            mix = ((top[i] * (256 - lower) + bottom[i] * lower + HALVES) >> 8) & LANES;
            if (much < 256) {
                memcpy(&under, o, 4);
                mix = ((spread(under) * (256 - much) + mix * much + HALVES) >> 8) & LANES;
            }
            under = squeeze(mix) | 0xFF000000u;
            memcpy(o, &under, 4);
        }
    }
    free(a);
    free(b);
    free(sums);
    free(left);
    free(fx);
    free(wide);
    return 0;
}

/* The rectangle x, y, w, h of a frame (BGRA, opaque) blurred (`kind` 0:
 * a Gaussian of `strength` pixels) or made into squares (`kind` 1, each
 * `strength` pixels wide), where it stands: as much of it as `amount`
 * says (0 to 256) and, where `mask` is given, as its selection lets
 * through (a byte a pixel of the frame, 0 to 255, `mstride` a row). What
 * is around the rectangle is read, never written. 0, or -1 with no
 * memory for it. */
SV_API int sv_blur(uint8_t *pixels, int width, int height, int stride, const uint8_t *mask, int mstride,
                   int x, int y, int w, int h, int kind, double strength, int amount)
{
    if (x < 0) {
        w += x;
        x = 0;
    }
    if (y < 0) {
        h += y;
        y = 0;
    }
    if (w > width - x)
        w = width - x;
    if (h > height - y)
        h = height - y;
    if (w <= 0 || h <= 0 || amount <= 0 || !(strength > 0))
        return 0;
    if (amount > 256)
        amount = 256;
    if (kind == 1) {
        int side = strength < 2 ? 2 : strength > MOST_REACH ? MOST_REACH : (int)(strength + 0.5);

        pixelate(pixels, width, height, stride, mask, mstride, x, y, w, h, side, (unsigned)amount);
        return 0;
    }
    return blur(pixels, width, height, stride, mask, mstride, x, y, w, h,
                strength > MOST_REACH ? MOST_REACH : strength, (unsigned)amount);
}

/* ------------------------------------------------------------ pictures */
SV_API void sv_free(void *memory)
{
    free(memory);
}

/* A PNG's pixels, or those of a WebP that keeps them exactly, BGRA
 * premultiplied, `*width` × `*height`, each row straight after the last:
 * for sv_free. NULL when it is neither, the FFmpeg here cannot read it, or
 * it is broken. No thread but the caller's, and nothing shared: any
 * number at once. */
SV_API uint8_t *sv_picture(const uint8_t *data, int size, int *width, int *height)
{
    static const uint8_t png[8] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n'};
    enum AVCodecID id = AV_CODEC_ID_NONE;
    const AVCodec *codec;
    AVCodecContext *context = NULL;
    AVPacket *packet = NULL;
    AVFrame *frame = NULL;
    struct SwsContext *sws = NULL;
    uint8_t *out = NULL, *planes[4] = {NULL};
    int strides[4] = {0}, ok = 0;

    /* A PNG, or a WebP that keeps its pixels exactly ("VP8L"): one that
     * does not comes out a little otherwise from one FFmpeg to the next,
     * and from Qt's reader, which is left to read it. */
    if (size >= 8 && !memcmp(data, png, 8))
        id = AV_CODEC_ID_PNG;
    else if (size >= 16 && !memcmp(data, "RIFF", 4) && !memcmp(data + 8, "WEBPVP8L", 8))
        id = AV_CODEC_ID_WEBP;
    codec = id != AV_CODEC_ID_NONE ? avcodec_find_decoder(id) : NULL;
    if (!codec)
        return NULL;
    context = avcodec_alloc_context3(codec);
    packet = av_packet_alloc();
    frame = av_frame_alloc();
    if (!context || !packet || !frame || av_new_packet(packet, size) < 0)
        goto end;
    memcpy(packet->data, data, size);
    context->thread_count = 1;
    if (avcodec_open2(context, codec, NULL) < 0 || avcodec_send_packet(context, packet) < 0)
        goto end;
    if (avcodec_receive_frame(context, frame) < 0) {
        /* Some decoders give their one picture only when told no more comes. */
        avcodec_send_packet(context, NULL);
        if (avcodec_receive_frame(context, frame) < 0)
            goto end;
    }
    if (frame->width < 1 || frame->height < 1 || frame->width > 16384 || frame->height > 16384)
        goto end;
    sws = sws_alloc_context();
    if (!sws)
        goto end;
    av_opt_set_int(sws, "srcw", frame->width, 0);
    av_opt_set_int(sws, "srch", frame->height, 0);
    av_opt_set_int(sws, "src_format", frame->format, 0);
    av_opt_set_int(sws, "dstw", frame->width, 0);
    av_opt_set_int(sws, "dsth", frame->height, 0);
    av_opt_set_int(sws, "dst_format", AV_PIX_FMT_BGRA, 0);
    av_opt_set_int(sws, "sws_flags", SWS_BILINEAR | SWS_ACCURATE_RND | SWS_FULL_CHR_H_INT, 0);
    if (sws_init_context(sws, NULL, NULL) < 0)
        goto end;
    if (!is_rgb(frame->format))
        sws_setColorspaceDetails(sws, sws_getCoefficients(SWS_CS_ITU601), full_range(frame),
                                 sws_getCoefficients(SWS_CS_ITU709), 1, 0, 1 << 16, 1 << 16);
    out = malloc((size_t)frame->width * frame->height * 4);
    if (!out)
        goto end;
    planes[0] = out;
    strides[0] = frame->width * 4;
    if (sws_scale(sws, (const uint8_t *const *)frame->data, frame->linesize, 0, frame->height, planes, strides) < 0)
        goto end;
    if (has_alpha(frame->format)) {
        AVFrame view = {0};
        view.data[0] = out;
        view.linesize[0] = strides[0];
        view.width = frame->width;
        view.height = frame->height;
        premultiply(&view);
    }
    *width = frame->width;
    *height = frame->height;
    ok = 1;
end:
    if (!ok) {
        free(out);
        out = NULL;
    }
    sws_freeContext(sws);
    av_frame_free(&frame);
    av_packet_free(&packet);
    avcodec_free_context(&context);
    return out;
}

/* ---------------------------------------------------------------- tags */
typedef struct Lines {
    char *out;
    int size, used;
} Lines;

/* "name=value\n", the value on one line; dropped when it does not fit. */
static void add_line(Lines *lines, const char *name, const char *value)
{
    int need = (int)strlen(name) + (int)strlen(value) + 2;
    char *at;

    if (!*value || lines->used + need >= lines->size)
        return;
    at = lines->out + lines->used;
    lines->used += snprintf(at, lines->size - lines->used, "%s=%s\n", name, value);
    for (char *p = at + strlen(name) + 1; *p && p[1]; p++)
        if (*p == '\n' || *p == '\r')
            *p = ' ';
}

static void add_number(Lines *lines, const char *name, int64_t value)
{
    char text[32];
    snprintf(text, sizeof(text), "%lld", (long long)value);
    add_line(lines, name, text);
}

static void add_tags(Lines *lines, const AVDictionary *tags)
{
    const AVDictionaryEntry *tag = NULL;
    char name[80];

    while ((tag = av_dict_get(tags, "", tag, AV_DICT_IGNORE_SUFFIX))) {
        int i = snprintf(name, sizeof(name), "tag:");
        for (const char *p = tag->key; *p && i < (int)sizeof(name) - 1; p++)
            name[i++] = (char)(*p >= 'A' && *p <= 'Z' ? *p + 32 : *p);
        name[i] = 0;
        add_line(lines, name, tag->value);
    }
}

/* The picture attached to the file at `path` (an album's cover, a film's
 * poster), as the file stores it (a PNG's or a JPEG's bytes): `size`
 * bytes, to be freed with sv_free(). NULL when it has none. */
SV_API uint8_t *sv_file_cover(const char *path, int *size)
{
    AVFormatContext *format = NULL;
    uint8_t *out = NULL;

    *size = 0;
    if (avformat_open_input(&format, path, NULL, NULL) < 0)
        return NULL;
    for (unsigned i = 0; i < format->nb_streams && !out; i++) {
        AVStream *stream = format->streams[i];
        if ((stream->disposition & AV_DISPOSITION_ATTACHED_PIC) && stream->attached_pic.size > 0) {
            out = malloc(stream->attached_pic.size);
            if (out) {
                memcpy(out, stream->attached_pic.data, stream->attached_pic.size);
                *size = stream->attached_pic.size;
            }
        }
    }
    avformat_close_input(&format);
    return out;
}

/* What the file at `path` says of itself, into `out` (`size` bytes), a
 * "name=value" line each: its tags as "tag:title" (the file's, then its
 * sound's and its picture's own, the first said standing), and
 * duration_us, bit_rate, video_bit_rate, video_codec, hdr, audio_bit_rate,
 * audio_codec, sample_rate, channels. The count of bytes written, < 0
 * when the file cannot be read. */
SV_API int sv_file_tags(const char *path, char *out, int size)
{
    AVFormatContext *format = NULL;
    Lines lines = {out, size, 0};
    int video, audio;

    if (size < 1)
        return -1;
    out[0] = 0;
    if (avformat_open_input(&format, path, NULL, NULL) < 0)
        return -1;
    if (avformat_find_stream_info(format, NULL) < 0) {
        avformat_close_input(&format);
        return -1;
    }
    video = av_find_best_stream(format, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0);
    audio = av_find_best_stream(format, AVMEDIA_TYPE_AUDIO, -1, -1, NULL, 0);
    if (video >= 0 && (format->streams[video]->disposition & AV_DISPOSITION_ATTACHED_PIC))
        video = -1;                     /* a cover is no picture to play */
    add_tags(&lines, format->metadata);
    if (audio >= 0)
        add_tags(&lines, format->streams[audio]->metadata);
    if (video >= 0)
        add_tags(&lines, format->streams[video]->metadata);
    if (format->duration != AV_NOPTS_VALUE)
        add_number(&lines, "duration_us", format->duration);
    if (format->bit_rate > 0)
        add_number(&lines, "bit_rate", format->bit_rate);
    if (video >= 0) {
        const AVCodecParameters *par = format->streams[video]->codecpar;
        if (par->bit_rate > 0)
            add_number(&lines, "video_bit_rate", par->bit_rate);
        add_line(&lines, "video_codec", avcodec_get_name(par->codec_id));
        add_number(&lines, "hdr", par->color_trc == AVCOL_TRC_SMPTE2084 || par->color_trc == AVCOL_TRC_ARIB_STD_B67);
    }
    if (audio >= 0) {
        const AVCodecParameters *par = format->streams[audio]->codecpar;
        if (par->bit_rate > 0)
            add_number(&lines, "audio_bit_rate", par->bit_rate);
        add_line(&lines, "audio_codec", avcodec_get_name(par->codec_id));
        add_number(&lines, "sample_rate", par->sample_rate);
        add_number(&lines, "channels", par->ch_layout.nb_channels);
    }
    avformat_close_input(&format);
    return lines.used;
}

/* --------------------------------------------------------------- sound */
/* A file's sound, read from any sample on: for the sound engine to play
 * until it has the file's sound extracted. Samples are counted at the rate
 * asked for, from the sound's own first one (as the extracted sound is
 * laid: FFmpeg writes it from there). Out comes two channels a sample,
 * float: one channel twice, more than two mixed down to two. */
typedef struct SvSound {
    char *path;
    AVFormatContext *format;
    AVCodecContext *codec;
    AVStream *stream;
    AVPacket *packet;
    AVFrame *frame;
    struct SwrContext *swr;
    int index, rate, channels, in_rate, in_format, in_channels;
    int64_t start_us, total;
    /* The sample the first one held is, or the next to come when none is;
     * known (`placed`) once a frame has come since the last seek. */
    int64_t next;
    int placed, eof, sent_end;
    int fresh;              /* nothing read since it was opened: it is at its start */
    float *held;
    int held_count, held_size;
    pthread_mutex_t lock;
} SvSound;

static void sound_unload(SvSound *s)
{
    swr_free(&s->swr);
    avcodec_free_context(&s->codec);
    avformat_close_input(&s->format);
    s->stream = NULL;
}

/* The file opened and its sound's decoder made, at the file's start. */
static int sound_load(SvSound *s)
{
    const AVCodec *codec = NULL;
    int ret = avformat_open_input(&s->format, s->path, NULL, NULL);

    if (ret >= 0)
        ret = avformat_find_stream_info(s->format, NULL);
    if (ret >= 0)
        ret = s->index = av_find_best_stream(s->format, AVMEDIA_TYPE_AUDIO, -1, -1, &codec, 0);
    if (ret >= 0) {
        s->stream = s->format->streams[s->index];
        s->codec = avcodec_alloc_context3(codec);
        ret = s->codec ? avcodec_parameters_to_context(s->codec, s->stream->codecpar) : AVERROR(ENOMEM);
    }
    if (ret >= 0) {
        s->codec->pkt_timebase = s->stream->time_base;
        ret = avcodec_open2(s->codec, codec, NULL);
    }
    if (ret < 0) {
        sound_unload(s);
        return ret;
    }
    for (unsigned i = 0; i < s->format->nb_streams; i++)
        if ((int)i != s->index)
            s->format->streams[i]->discard = AVDISCARD_ALL;
    s->held_count = 0;
    s->next = 0;
    s->eof = s->sent_end = s->placed = 0;
    s->fresh = 1;
    return 0;
}

SV_API void sv_sound_close(SvSound *s)
{
    if (!s)
        return;
    pthread_mutex_destroy(&s->lock);
    sound_unload(s);
    free(s->held);
    av_frame_free(&s->frame);
    av_packet_free(&s->packet);
    free(s->path);
    free(s);
}

SV_API SvSound *sv_sound_open(const char *path, int rate, char *error, int error_size)
{
    SvSound *s = calloc(1, sizeof(*s));
    int64_t length = 0;
    int ret = AVERROR(ENOMEM);

    if (!s)
        return NULL;
    pthread_mutex_init(&s->lock, NULL);
    s->rate = rate > 0 ? rate : 48000;
    s->path = strdup(path);
    s->packet = av_packet_alloc();
    s->frame = av_frame_alloc();
    if (s->path && s->packet && s->frame)
        ret = sound_load(s);
    if (ret < 0) {
        if (error && error_size > 0 && ret == AVERROR_STREAM_NOT_FOUND)
            snprintf(error, error_size, "no sound");
        else if (error && error_size > 0)
            av_strerror(ret, error, error_size);
        sv_sound_close(s);
        return NULL;
    }
    s->channels = s->codec->ch_layout.nb_channels == 1 ? 1 : 2;
    s->start_us = s->stream->start_time != AV_NOPTS_VALUE
        ? av_rescale_q(s->stream->start_time, s->stream->time_base, AV_TIME_BASE_Q) : 0;
    if (s->stream->duration != AV_NOPTS_VALUE && s->stream->duration > 0)
        length = av_rescale_q(s->stream->duration, s->stream->time_base, AV_TIME_BASE_Q);
    else if (s->format->duration != AV_NOPTS_VALUE)
        length = s->format->duration;
    s->total = av_rescale(length, s->rate, 1000000);
    return s;
}

/* [0] its samples in all (as the file says its length), [1] the rate of
 * the file's own, [2] its channels, [3] where its first sample is in the
 * file's time, in microseconds. */
SV_API void sv_sound_info(SvSound *s, int64_t *out)
{
    int64_t file_start;

    memset(out, 0, 4 * sizeof(*out));
    pthread_mutex_lock(&s->lock);
    if (s->format) {
        file_start = s->format->start_time != AV_NOPTS_VALUE ? s->format->start_time : 0;
        out[0] = s->total;
        out[1] = s->codec->sample_rate;
        out[2] = s->codec->ch_layout.nb_channels;
        out[3] = s->start_us - file_start;
    }
    pthread_mutex_unlock(&s->lock);
}

/* What is decoded first after a seek is not right yet: an MP3's frame
 * leans on up to 511 bytes of the frames before it, which in a quiet
 * passage is ten of them. So a seek goes this far before the sample
 * wanted, in microseconds, and what comes before it is let go. */
#define SOUND_RUN_IN 300000

static void sound_seek(SvSound *s, int64_t start)
{
    int64_t at = s->start_us + av_rescale(start, 1000000, s->rate) - SOUND_RUN_IN;
    int64_t ts = av_rescale_q(at, AV_TIME_BASE_Q, s->stream->time_base);

    if (at <= s->start_us) {
        /* Its start: the file opened anew. A seek there lands on the
         * first packet in one container and past it in the next (an
         * AAC's first packet is before its sound's start), or fails. */
        sound_unload(s);
        sound_load(s);
        return;
    }
    /* The last packet at or before it. */
    if (avformat_seek_file(s->format, s->index, INT64_MIN, ts, ts, 0) < 0
            && avformat_seek_file(s->format, s->index, INT64_MIN, ts, INT64_MAX, 0) < 0) {
        /* Nowhere to go: silence, rather than the sound of another place. */
        s->held_count = 0;
        s->eof = 1;
        s->placed = 0;
        return;
    }
    avcodec_flush_buffers(s->codec);
    swr_free(&s->swr);
    s->held_count = 0;
    s->eof = s->sent_end = s->placed = 0;
    /* Where it is taken to have landed, should the file give no times. */
    s->next = FFMAX(0, av_rescale(at - s->start_us, s->rate, 1000000));
}

static int sound_resampler(SvSound *s, const AVFrame *frame)
{
    AVChannelLayout in = {0}, out = {0};
    int ret;

    if (s->swr && s->in_rate == frame->sample_rate && s->in_format == frame->format
            && s->in_channels == frame->ch_layout.nb_channels)
        return 0;
    swr_free(&s->swr);
    if (frame->ch_layout.order == AV_CHANNEL_ORDER_UNSPEC || !av_channel_layout_check(&frame->ch_layout))
        av_channel_layout_default(&in, frame->ch_layout.nb_channels);
    else if (av_channel_layout_copy(&in, &frame->ch_layout) < 0)
        return -1;
    av_channel_layout_default(&out, s->channels);
    ret = swr_alloc_set_opts2(&s->swr, &out, AV_SAMPLE_FMT_FLT, s->rate, &in, frame->format, frame->sample_rate,
                              0, NULL);
    if (ret >= 0)
        ret = swr_init(s->swr);
    av_channel_layout_uninit(&in);
    av_channel_layout_uninit(&out);
    if (ret < 0) {
        swr_free(&s->swr);
        return -1;
    }
    s->in_rate = frame->sample_rate;
    s->in_format = frame->format;
    s->in_channels = frame->ch_layout.nb_channels;
    return 0;
}

/* Room for `count` more samples held. */
static int sound_room(SvSound *s, int count)
{
    if (s->held_count + count > s->held_size) {
        int size = s->held_count + count + 4096;
        float *held = realloc(s->held, (size_t)size * s->channels * sizeof(float));
        if (!held)
            return -1;
        s->held = held;
        s->held_size = size;
    }
    return 0;
}

/* Decode on until some samples are held, or the sound ends. */
static void sound_more(SvSound *s)
{
    int errors = 0;

    while (!s->eof && !s->held_count) {
        int ret = avcodec_receive_frame(s->codec, s->frame);

        if (ret == AVERROR(EAGAIN)) {
            if (s->sent_end) {
                s->eof = 1;
                break;
            }
            ret = av_read_frame(s->format, s->packet);
            if (ret < 0) {
                avcodec_send_packet(s->codec, NULL);
                s->sent_end = 1;
                continue;
            }
            if (s->packet->stream_index == s->index && avcodec_send_packet(s->codec, s->packet) < 0 && ++errors > 64)
                s->eof = 1;
            av_packet_unref(s->packet);
            continue;
        }
        if (ret < 0) {
            /* The end: what the resampler still holds comes out. */
            if (s->swr && ret == AVERROR_EOF) {
                int left = swr_get_out_samples(s->swr, 0);
                if (left > 0 && !sound_room(s, left)) {
                    uint8_t *into = (uint8_t *)s->held;
                    int got = swr_convert(s->swr, &into, left, NULL, 0);
                    if (got > 0)
                        s->held_count = got;
                }
            }
            if (ret == AVERROR_EOF || ++errors > 64)
                s->eof = 1;
            continue;
        }
        if (!s->placed) {
            int64_t ts = s->frame->best_effort_timestamp;
            if (ts != AV_NOPTS_VALUE)
                s->next = av_rescale(av_rescale_q(ts, s->stream->time_base, AV_TIME_BASE_Q) - s->start_us,
                                     s->rate, 1000000);
            s->placed = 1;
        }
        if (!sound_resampler(s, s->frame)) {
            int count = swr_get_out_samples(s->swr, s->frame->nb_samples);
            if (count > 0 && !sound_room(s, count)) {
                uint8_t *into = (uint8_t *)(s->held + (size_t)s->held_count * s->channels);
                int got = swr_convert(s->swr, &into, count, (const uint8_t **)s->frame->extended_data,
                                      s->frame->nb_samples);
                if (got > 0)
                    s->held_count += got;
            }
        }
        av_frame_unref(s->frame);
    }
}

/* `count` samples from sample `start` on into `out` (two floats each):
 * silence where the file has none. How many were the file's. */
SV_API int sv_sound_read(SvSound *s, int64_t start, int count, float *out)
{
    int done = 0, heard = 0;

    memset(out, 0, (size_t)count * 2 * sizeof(float));
    if (count <= 0 || start < 0)
        return 0;
    pthread_mutex_lock(&s->lock);
    /* On from where it is, or a little further (decoded on, and let go):
     * anywhere else is sought. Just opened, it is at its start. */
    if (s->format
            && (s->fresh ? start > s->rate / 2 : !s->placed || start < s->next || start - s->next > s->rate / 2))
        sound_seek(s, start);
    if (!s->format) {
        pthread_mutex_unlock(&s->lock);
        return 0;                       /* it could not be opened again */
    }
    s->fresh = 0;
    while (done < count) {
        int64_t skip;
        int take;

        if (!s->held_count) {
            if (s->eof)
                break;
            sound_more(s);
            continue;
        }
        if (start + done < s->next) {
            /* The sound has none here (it starts later, or has a hole). */
            int64_t gap = s->next - (start + done);
            done += (int)FFMIN(gap, count - done);
            continue;
        }
        skip = start + done - s->next;
        if (skip >= s->held_count) {
            s->next += s->held_count;
            s->held_count = 0;
            continue;
        }
        take = (int)FFMIN(s->held_count - skip, count - done);
        if (s->channels == 2)
            memcpy(out + (size_t)done * 2, s->held + (size_t)skip * 2, (size_t)take * 2 * sizeof(float));
        else
            for (int i = 0; i < take; i++)
                out[(done + i) * 2] = out[(done + i) * 2 + 1] = s->held[skip + i];
        s->held_count -= (int)skip + take;
        memmove(s->held, s->held + (size_t)((int)skip + take) * s->channels,
                (size_t)s->held_count * s->channels * sizeof(float));
        s->next += skip + take;
        done += take;
        heard += take;
    }
    pthread_mutex_unlock(&s->lock);
    return heard;
}
