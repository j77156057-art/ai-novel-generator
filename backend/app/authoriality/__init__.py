"""作者性层（Round 9 P0）：作者性合约 + 五项高精度 shadow 指标。

- ``contract``：作者确认的轻量合约（存储、CAS、所有权、effective 投影）；
- ``shadow``：只读 shadow 报告（前情重述/设定标签复读/章末总结/节奏均匀/POV 越界）。

P0 不接生成提示词、不启用 Creative Spark、不改文学仲裁或去 AI 味改写默认逻辑。
"""
from app.authoriality import contract, shadow

__all__ = ["contract", "shadow"]
