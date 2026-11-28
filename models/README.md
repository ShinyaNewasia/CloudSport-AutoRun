# models — 模型文件

| 文件 | 用途 |
|---|---|
| `retinaface_mv1_0.25.onnx` | 人脸检测模型：输出人脸框与 5 个关键点（双眼、鼻尖、双嘴角） |

运行 `人脸标注.bat` 或 `tools/detect_face.py` 时自动加载，依赖 `numpy` + `onnxruntime`
（用 `scripts/setup.bat face` 安装）。

## 说明

- 模型来自 App 客户端，仅用于**本地离线标注**，不会上传
- 可用环境变量 `CLOUDSPORT_FACE_MODEL` 指向其他模型文件
- 需要人脸关键点 + 取景质量门时，脚本会检查标注内容与照片的 SHA-256 是否匹配；不匹配即报错停止，不会带着错标注发请求
