# Models

## face_detection_yunet_2023mar.onnx

YuNet, the face detector the Speakers panel runs through OpenCV
(`cv2.FaceDetectorYN`, in `modules/face_detection.py`) to pick a portrait for
each speaker.

- Source: <https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet>
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
  (232,589 bytes)
- Paper: Wu, Peng, Yu, "YuNet: A Tiny Millisecond-level Face Detector",
  Machine Intelligence Research, 2023
- By Shiqi Yu and the OpenCV team, under the MIT License (`LICENSE` here)

The 2023mar file has a fixed input shape, which OpenCV 4's DNN engine and
OpenCV 5's default one both resize to each frame. OpenCV 5 forced onto its
ONNX Runtime engine needs the 2026may re-export with dynamic dimensions instead.

It was trained on faces of about 10 to 300 pixels: `face_detection` looks at a
frame at up to 1280 pixels, and again at 320 when that finds nothing, for
close-ups.

It replaced MediaPipe's BlazeFace (full-range), which needed MediaPipe and
with it a second OpenCV and matplotlib, had no build for Haiku, and on film
footage missed small faces in wide shots and took hands and flowers for faces.

## text_detection_ppocrv3_2023may.onnx

PP-OCRv3's text detector (DB), which the Transcription panel's "On-screen
text" engine runs through OpenCV (`cv2.dnn_TextDetectionModel_DB`, in
`modules/screen_text.py`) to find the lines of text burned into a video's
picture; an OCR add-on then reads them.

- Source: <https://github.com/opencv/opencv_zoo/tree/main/models/text_detection_ppocr>,
  converted there from PaddleOCR's `ch_PP-OCRv3_det_infer`
- SHA-256: `03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587`
  (2,423,490 bytes). opencv_zoo's `text_detection_en_ppocrv3_2023may.onnx`
  and `text_detection_cn_ppocrv3_2023may.onnx` are this same file; it finds
  Latin and CJK text alike.
- Paper: Li et al., "PP-OCRv3: More Attempts for the Improvement of Ultra
  Lightweight OCR System", 2022
- By the PaddlePaddle authors, under the Apache License 2.0
  (`text_detection_ppocrv3.LICENSE` here)

Frames are searched at 960 pixels on their longer side; where OpenCV cannot
run it, `screen_text.ClassicDetector` (MSER and morphology) finds the lines
instead.
