from dataclasses import dataclass


@dataclass(frozen=True)
class TabConfig:
    name: str
    tab_class: type
    uses_outbound_plan: bool = False
