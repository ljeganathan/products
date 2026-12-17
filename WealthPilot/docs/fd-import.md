# Fixed deposit import (bank file)

Data Imports > **Fixed deposits (bank file)**. Reads the FD summary a bank gives you (`.xls` or `.xlsx`; the HDFC layout is supported) and shows every row before anything is saved.

## What each row can be
| Row is | Meaning | Choices |
|---|---|---|
| New | Not seen before | Add (default) or Skip |
| Already imported | Same deposit, same figures | Skip only |
| Figures changed | Same deposit, the bank now shows a different amount, maturity or rate (part-liquidation, sweep-in) | Update (shows old and new) or Skip |
| Matches your entry | Same bank, start date, maturity date and amount as a deposit you added by hand | Link (default), Add as new, or Skip |
| Repeated in file | The same deposit twice in one file | Skip only |
| Closed by you | You closed it here earlier | Skip only |
| Can't read | Missing or invalid values; the reasons are listed | Skip only |

Nothing is silently dropped or overwritten: only **New** rows are added without a choice, and every other change needs an explicit one. A summary says how many were added, updated, linked and skipped. Linking fills only a blank maturity amount; figures you entered are kept. Deposits you imported earlier that are missing from a later file are listed but never closed automatically. Each change is in the Audit log.

## What is stored
Not the account number. Only its last 4 digits and a keyed hash (HMAC with `PII_HMAC_KEY`) of bank + account + start date, which is how the same deposit is recognised next time. The file itself is read in memory and not kept. The preview also checks that the rows add up to the bank's own total.

## Notes
* Deposits are added under General; give each a goal with Edit. Compounding is quarterly (the bank's maturity amount matches it), and the app follows the bank's stated maturity amount.
* Needs the `xlrd` library (added to the backend requirements), so rebuild the API image once: `docker compose build api`.
* Migration `d7a3b5e8f241` adds three columns to `fixed_deposits` (`source`, `account_last4`, `import_key`); existing rows are unchanged.
