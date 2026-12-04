"""The copyright and licence notice shown on the sign-in page and at the foot of every page. No licence file exists in the project yet:
replace LICENSE_NOTICE with the real terms when decided."""
from datetime import date

APP_NAME = "Centromix"
LICENSE_NOTICE = "Licensed for internal use only. All rights reserved."


def notice() -> str:
    return f"© {date.today().year} {APP_NAME}. {LICENSE_NOTICE}"
