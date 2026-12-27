"""作者性层（Round 9 P0）：作者性合约 + 五项高精度 shadow 指标。

- ``contract``：作者确认的轻量合约（存储、CAS、所有权、effective 投影）；
- ``shadow``：只读 shadow 报告（前情重述/设定标签复读/章末总结/节奏均匀/POV 越界）；
- ``context``：Phase B 软焦点层选择/渲染 + prompt trace（Writer 初稿/流式/重生成/预检）。

仍不启用 Creative Spark、不改文学仲裁或去 AI 味改写默认逻辑；无生效合约时旧提示词零变化。
"""
from app.authoriality import contract, shadow

__all__ = ["contract", "shadow"]
