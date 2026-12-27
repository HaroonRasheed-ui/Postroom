# Detection models (used to keep video titles and chips off people and objects)

| File | Source | License |
|---|---|---|
| `face_detection_yunet_2023mar.onnx` | [opencv_zoo / face_detection_yunet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | MIT |
| `object_detection_nanodet_2022nov.onnx` | [opencv_zoo / object_detection_nanodet](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_nanodet) (NanoDet-Plus, COCO 80 classes) | Apache 2.0 |

Both run on the CPU through OpenCV's DNN module (`opencv-python-headless>=4.9,<5`); no GPU or extra package.
