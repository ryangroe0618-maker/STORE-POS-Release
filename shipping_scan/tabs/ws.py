from ..scan_tab import ScanTab
from .base import TabConfig


class WSScanTab(ScanTab):
    """WS 전용 기능을 추가하는 확장 지점."""


CONFIG = TabConfig(name="WS", tab_class=WSScanTab)
