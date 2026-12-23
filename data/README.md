# data/

| Folder | Committed? | Contents |
|---|---|---|
| `data/generators/` | Yes | Synthetic document generator (code) |
| `data/SOURCES.md` | Yes | Source register: tier, origin and licence for every item |
| `data/CLEANING.md` | Yes | Normalisation, cleaning and exclusion steps (added with the generator) |
| `data/private/` | **Never** (git-ignored) | Real or layout-reference documents, used locally only and only with permission |
| `data/raw/` | **Never** (git-ignored) | Scratch input |

Rules:
- Only `synthetic`, `public-real` (licence recorded) or `authorised-anonymised` (permission recorded) material may be committed.
- Before every commit run `git status` and confirm nothing from `data/private/` or any `.env` appears. CI also runs gitleaks.
