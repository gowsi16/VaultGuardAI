"""A custom detector must explicitly label ID cards. Generic 'card' is ambiguous."""
from .person_detector import YoloDetector


class IDCardDetector(YoloDetector):
    key = "id_card"
    labels = {name: "id_card" for name in ("idcard", "identitycard", "identificationcard", "employeeidcard")}
