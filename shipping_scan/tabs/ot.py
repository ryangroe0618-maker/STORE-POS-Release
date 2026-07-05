from ..scan_tab import ScanTab
from .base import TabConfig


class OTScanTab(ScanTab):
    """POIZON 출고 예정 수량을 사용하는 OT 전용 탭."""


CONFIG = TabConfig(
    name="OT",
    tab_class=OTScanTab,
    uses_outbound_plan=True,
)
