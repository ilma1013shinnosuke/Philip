"""Stable product identity with compatibility names kept explicit."""

PRODUCT_NAME = "Philip"
PRODUCT_DISPLAY_NAME = "フィリップ"
PRODUCT_ROLE = "Local Development Steward"
FORMER_NAME = "Tsumu"
COMPATIBILITY_CLI = "tsumu"
CODENAME = "Hermes"


def product_identity() -> dict[str, str]:
    return {
        "name": PRODUCT_NAME,
        "display_name": PRODUCT_DISPLAY_NAME,
        "role": PRODUCT_ROLE,
        "former_name": FORMER_NAME,
        "compatibility_cli": COMPATIBILITY_CLI,
        "codename": CODENAME,
    }
