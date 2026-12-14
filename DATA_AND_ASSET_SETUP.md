# Data and Model Asset Setup

The public-source candidate excludes all runtime data and model files because redistribution rights have not been confirmed. It will not run the full recognition workflow until authorized assets are supplied.

The application currently expects:

- Dictionary and retrieval data beneath `outputs/`
- Model weights, class maps, and retrieval templates beneath `ocr_prototype/artifacts/`
- Study and heritage content beneath `ocr_prototype/web/`
- The Noto Serif Tangut font under `ocr_prototype/artifacts/font/` if glyph rendering requires it

Before adding an asset to a public release, record its creator/source, exact file path, license or written permission, attribution text, and allowed redistribution/use. If permission is unavailable, keep the asset outside the repository and document a lawful private provisioning process.
