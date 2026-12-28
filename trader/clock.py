from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


class AsiaKolkataClock:
    def __init__(self, fixed: Optional[datetime] = None):
        self.fixed = fixed

    def now(self) -> datetime:
        if self.fixed is not None:
            if self.fixed.tzinfo is None:
                return self.fixed.replace(tzinfo=IST)
            return self.fixed.astimezone(IST)
        return datetime.now(IST)
