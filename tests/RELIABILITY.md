# Defensive substitute tests
`python3 -m unittest discover -s tests -v` exercises the actual CLI and SQLite, with temporary synthetic inboxes. See `local-test-output.txt`.

Coverage: genuinely distinct receipts with identical amounts; byte replay after restart; reformat replay; conflicting content for an existing reference; unsupported data, duplicate fields and corrupted encoding; ambiguous classifier input; inert action-like context; refusing an invalid tool payload; a bounded locked-DB retry; stop before mutation; stop inside an uncommitted transaction; real file-drop trigger; symlink check.

See [official Life Admin Trap Pack results](trap-pack/RESULTS.md) for the four organizer files and the control. Two formats were ignored; two text inputs went to review. No extraction success is claimed.
