BASE ?= origin/main

.PHONY: check-comments
check-comments:
	uv run skills/helix/scripts/check-comments.py --base $(BASE)
