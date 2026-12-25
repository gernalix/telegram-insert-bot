# Telegram Insert Bot

Read [README.md](README.md) for action definitions and [SECURITY.md](SECURITY.md)
for the public source boundary. Use [project-capsule.yaml](project-capsule.yaml)
to select checks.

- Keep private chat authorization and a single polling instance. Never start a
  poller or send messages to verify a source change.
- Preserve the transaction that commits the row and its update receipt together.
  Exercise retries, rollbacks and actions disabled during a conversation.
- Review new public files individually and update `tools/sources.txt` after review.
  Stage the intended paths and run `python3 -B tools/public_tree.py`.
- With the pinned requirements, run `python3 -B -m unittest discover -s tests -v`.
  Use temporary databases and mocked chat interactions. Verify the Test and
  Security workflows on the published commit.
