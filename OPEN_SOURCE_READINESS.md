# Open Source Release Readiness

## Current decision

This source copy has a proposed MIT license for original code, but the project team must verify the copyright holders before publication. Redistribution rights have not been confirmed for all dictionaries, scanned pages, glyph crops, study content, photos, and trained model artifacts.

## Before publishing

- Confirm every contributor/copyright holder agrees to the MIT license in `LICENSE`; update its copyright line if needed.
- Review contributor ownership and obtain permission from each copyright holder.
- Resolve redistribution terms for each data source, dictionary, scan, glyph crop, photo, model, and font. Keep a source-to-license inventory.
- Confirm the Lucide icon notice is retained and review the license of each dependency and asset included in the public repository.
- Replace this candidate README with installation steps that use only assets the project is authorized to redistribute.
- Run the release audit on the exact archive or repository commit. Confirm there are no secrets, local paths, cloud state, database backups, user data, or unlicensed files.
- Revoke and rotate the MaaS API credential present in the private root `.env`; treat it as exposed. The candidate excludes the file, but that does not revoke the credential.
- Keep the GitHub repository private until the copyright, licensing, and credential-rotation items above are resolved. The owner has authenticated GitHub CLI for the private repository `Kaworu-COLD/xiazi`.

## Known exclusions

The candidate omits `.env`, `.deploy-creds.env`, `.auto-deploy/`, `.tmp/`, private keys, Terraform state, deployment logs, the RDS `.qp` backup, generated model and retrieval files, all `outputs/` content, dictionary JSON, source scans, evaluation photographs, study-content JSON, and heritage photographs.

The root project directory has no Git metadata or root project license. This source folder is a separate Git repository on `main`, with the remote `https://github.com/Kaworu-COLD/xiazi.git`. This is not a public release.
