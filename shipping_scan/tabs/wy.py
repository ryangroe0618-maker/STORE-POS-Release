from .base import TabConfig
from .online import OnlineScanTab


class WYScanTab(OnlineScanTab):
    """WY는 ONLINE과 동일하게 제품 바코드를 바로 스캔한다."""


CONFIG = TabConfig(name="WY", tab_class=WYScanTab)
