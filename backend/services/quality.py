import logging
import re
from dataclasses import dataclass

from backend.config import SENSITIVE_WORDS
from backend.services.text_processor import clean_html

logger = logging.getLogger(__name__)


@dataclass
class QualityResult:
    passed: bool
    score: float
    issues: list[str]


def check_quality(title: str, content: str) -> QualityResult:
    issues: list[str] = []
    text = f"{title}\n{content}"
    clean = clean_html(text)

    for word in SENSITIVE_WORDS:
        if word in clean:
            issues.append(f"敏感词: {word}")

    if len(clean) < 50:
        issues.append("内容过短")

    if len(title.strip()) < 4:
        issues.append("标题过短")

    # Simple readability: avg sentence length
    sentences = re.split(r"[。！？.!?]", clean)
    sentences = [s for s in sentences if s.strip()]
    if sentences:
        avg_len = sum(len(s) for s in sentences) / len(sentences)
        score = min(100.0, max(0.0, 100 - abs(avg_len - 40) * 1.5))
    else:
        score = 50.0
        issues.append("无可读句子")

    if score < 40:
        issues.append("可读性偏低")

    passed = len(issues) == 0
    return QualityResult(passed=passed, score=round(score, 1), issues=issues)
