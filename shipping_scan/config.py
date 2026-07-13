from pathlib import Path
import sys


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return runtime_root()


PRODUCT_INFO_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTw5vRa1eOkJkyOKPS-gz2rAqC4CcRqAO-qTGFh-wzQcP_p1c8SSB4V4CwqoLyOe1hZibDRsDEceomG/"
    "pub?gid=0&single=true&output=csv"
)
POIZON_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vSzpo-DtuISMc_boM0XnjqnY-1hIlD2s_LMhzbvaRWdeNFBxdtO1Z0Fl94s4Dxo52wOwrBfisgDyQYt/"
    "pub?gid=2077691561&single=true&output=csv"
)
KASHION_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTU9VO_90AH04WGk0CpddbLa5JHYZg4kiiG0UaHWMaGw82-hVcf5s-XcJtSGeErqMJYP22uy5jqdQ7a/"
    "pub?gid=429670088&single=true&output=csv"
)
BUYMA_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTZBOxAyzArARCW9RzCuiPwO2he7rx99JhEaD7l91mhY6ZiZ_urK_Z2DJo9gD53KybDwcdwYPVY-_ro/"
    "pub?gid=0&single=true&output=csv"
)
B_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vSfBvby00YLSVYN-dPya7lNeGxtvDHfDDFiW0FwrhW3dHpIIYvupt2yW-t-QNZQhlRjJ98dHIWdNaMC/"
    "pub?gid=594145141&single=true&output=csv"
)
P_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vRzG4kGawePQdGxZB9CII2zfEJKV4Vgdp4Ux3MmiXgr9KFHSX00xdOPFQZ_YyxO46lc0Jq-lcA8AuS5/"
    "pub?gid=594145141&single=true&output=csv"
)
KR_OUTBOUND_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vQSGUP7ZizELC9jJqGdxawP_HRsxo-fUZ_5BgMx8NUaEPTJYhH31iiH2-_NEE4Ff9UW3OATcxopoKEU/"
    "pub?gid=226771413&single=true&output=csv"
)
OUTBOUND_WEB_APP_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbxpM0FeOfGZawWdZ0J6C62ttFUZp5PZhB878sOBNQicFt4GIR6zF5osIGjLGGrVJ8T4kA/exec"
)
OUTBOUND_SPREADSHEET_ID = "1IZ1d6exXI-dFO5pFyKrPvhbBMQRdNIg9sXSRlSeJymw"
OUTBOUND_SHEET_NAME = "스퀘어원"
KASHION_WEB_APP_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbxzBOrRpU-zDYT_p3vf1d4oPf1Bv5QZ8cvXJW5HAqqN1p9IsnSERlHMnXi609iIampX/exec"
)
KASHION_SPREADSHEET_ID = "1Vm5Nxs76ELKyk7QFK_9ohRT2eFpXlVUseEhY5qyCE2A"
KASHION_SHEET_NAME = "스퀘어원"
DOWNLOAD_TIMEOUT = (5, 30)
DOWNLOAD_RETRIES = 3
UPLOAD_TIMEOUT = (10, 60)
UPLOAD_RETRIES = 3
DATABASE_PATH = data_root() / "출고_스캔.db"
