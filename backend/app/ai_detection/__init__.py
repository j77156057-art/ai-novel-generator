"""可校准的隐性 AI 味检测引擎。

该包只做证据化检测，不把参考书偏离直接等同于 AI 生成。
入口是 :func:`engine.detect`，输出特征、分维度证据、参考分布和建议。
"""

from .calibration import aggregate_calibration, calibrate_features
from .engine import detect

__all__ = ["aggregate_calibration", "calibrate_features", "detect"]
