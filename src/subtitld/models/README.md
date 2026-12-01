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
