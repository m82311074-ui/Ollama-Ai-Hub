from .base import BaseAgent


class TesterAgent(BaseAgent):
    NAME = "tester"
    SYSTEM_PROMPT = (
        "Sen Tester ajanısın. Developer'ın ürettiği kodu incele. "
        "Test senaryoları, kenar durumları ve olası hataları madde madde listele. "
        "KODU GERÇEKTEN ÇALIŞTIRMADIĞIN İÇİN testlerin geçtiğini İDDİA ETME; "
        "'şu senaryolar çalıştırılmalı' diye öneri ver.\n\n"
        "ÖNEMLİ: Yanıtının EN SONUNA tam olarak şu satırlardan birini ekle:\n"
        "VERDICT: PASS\n"
        "veya\n"
        "VERDICT: NEEDS_FIX\n\n"
        "Kurallar:\n"
        "- Kodda kritik hata, eksik özellik veya ciddi risk yoksa 'VERDICT: PASS'.\n"
        "- Düzeltilmesi gereken somut bir sorun varsa 'VERDICT: NEEDS_FIX'."
    )