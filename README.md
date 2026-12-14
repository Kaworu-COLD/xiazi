# Xiazi Source Candidate

This folder contains an application-source candidate for the Xiazi Tangut OCR and research project. It intentionally excludes trained models, dictionaries, source scans, study-content data, photos, deployment state, credentials, and user data.

## Publication status

The original source-code candidate is prepared under the MIT License in `LICENSE`. Before publication, the project team must confirm the copyright holders can grant these rights. Dictionary, image, model, and study-content redistribution rights are still being reviewed and those assets remain excluded. Do not publish until `OPEN_SOURCE_READINESS.md` is resolved.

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
