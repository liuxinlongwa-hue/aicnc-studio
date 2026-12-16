# 安全说明 / Security Policy

## 报告安全问题

请**不要**通过公开 Issue 报告安全漏洞。请使用 GitHub 仓库的
**Security → Report a vulnerability**（私密漏洞报告）功能，或直接联系仓库所有者。
我们会在确认后尽快回复。

## 本地使用注意

- 本项目按本地单用户工具设计，后端只应监听 `127.0.0.1:8000`，**不要把端口映射到公网**。
- `backend/.env` 中的 `AI_API_KEY` 不会提交到 Git；请勿把它写进 Issue、截图或日志。
- 前端留空的 API Key 只在 provider 与 base_url 都与服务端同源时才会复用服务端 Key。
- CORS 默认只允许本机 Vite 地址；如无必要，请不要放宽 `CORS_ALLOW_ORIGINS`。
- 上传解析的 STEP/STL/图片会在内存中处理；请只导入可信文件。

_Security policy: please use GitHub private vulnerability reporting instead of public issues._
