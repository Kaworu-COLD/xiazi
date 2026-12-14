# 夏字有据 · Xiazi

夏字有据是西夏文识别与研学应用。本仓库公开 Python 后端、网页界面及相关测试代码，提供字词检索、图像识读候选、来源查证与研学交互的实现。

## 开源范围与许可证

原创应用代码采用 [MIT License](LICENSE)。第三方图标声明见 [NOTICE-THIRD-PARTY.md](NOTICE-THIRD-PARTY.md)。仓库地址：https://github.com/Kaworu-COLD/xiazi 。

本次只公开源码，不包含模型权重、词典、扫描页、研学内容数据、照片、云端部署状态、密钥和用户数据。这些素材的再分发许可尚未确认，不能随源码发布。克隆仓库后，需另行提供合法取得的模型和数据才能运行完整识别流程；本仓库不提供已验证的在线 Demo 或完整恢复备份。

## Contents

- `ocr_prototype/`: web application and supporting Python source
- `ocr_prototype/web/`: HTML, CSS, and JavaScript interface code; content JSON and image assets are omitted
- `ocr_prototype/requirements*.txt`: runtime dependency lists
- `tests/`: source-level regression tests
- `.env.example`: blank configuration template
- `NOTICE-THIRD-PARTY.md`: retained third-party notice for Lucide icons

See [DATA_AND_ASSET_SETUP.md](DATA_AND_ASSET_SETUP.md) for the required private assets and [DEPLOYMENT.md](DEPLOYMENT.md) for setup and deployment guidance.

Run the included source-level Python tests with:

```powershell
python -m unittest discover -s . -t . -p "test_*.py"
```

These tests cover configuration and service helpers. Full OCR tests require the omitted model/data assets and additional native dependencies.

## Local setup

使用 Python 3.11 或 3.12，创建虚拟环境后安装依赖：

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r ocr_prototype/requirements-web.txt
```

按部署指南单独配置服务器环境变量。`.env.example` 仅为配置参考，程序不会自动读取 `.env`。不要将密钥或受限数据提交到 Git。

The application currently expects runtime data under `outputs/` and model artifacts under `ocr_prototype/artifacts/`; these are intentionally absent here.
