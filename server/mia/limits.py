"""Storage/input limits shared by the API and offline imports."""
MESSAGE_MAX_CHARS = 380_000  # ~110k tokens of French: a long paste fits the 128k of the mia.ou (Qwen4, 4/12)
