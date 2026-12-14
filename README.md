# 夏字有据 · Xiazi

Application source for the Xiazi Tangut OCR and research project (夏字有据：西夏文识别与研学应用). It intentionally excludes trained models, dictionaries, source scans, study-content data, photos, deployment state, credentials, and user data.

## Publication status

The source is being stored in the private GitHub repository `Kaworu-COLD/xiazi`. This is a source upload, not a live website deployment or a complete recovery backup. The proposed MIT License in `LICENSE` still requires confirmation from the copyright holders before a public release. Dictionary, image, model, and study-content redistribution rights are still being reviewed and those assets remain excluded. See `OPEN_SOURCE_READINESS.md` before making the repository public.

## Contents

- `ocr_prototype/`: web application and supporting Python source
- `ocr_prototype/web/`: HTML, CSS, and JavaScript interface code; content JSON and image assets are omitted
- `ocr_prototype/requirements*.txt`: runtime dependency lists
- `tests/`: source-level regression tests
- `.env.example`: blank configuration template
- `NOTICE-THIRD-PARTY.md`: retained third-party notice for Lucide icons

This source-only candidate does not include the data and model assets required for full OCR operation. See `DATA_AND_ASSET_SETUP.md` before attempting to run it.

Run the included source-level Python tests with:

```powershell
python -m unittest discover -s . -t . -p "test_*.py"
```

These tests cover configuration and service helpers. Full OCR tests require the omitted model/data assets and additional native dependencies.

## Local setup

Create a private `.env` file from `.env.example`, provide authorized model/data assets outside this candidate, and follow the project's deployment setup. Do not add credentials or restricted datasets to Git.

The application currently expects runtime data under `outputs/` and model artifacts under `ocr_prototype/artifacts/`; these are intentionally absent here.
