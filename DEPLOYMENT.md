# 安装与部署

## 源码与运行素材

此仓库包含应用源码，不包含完整网站运行包。先阅读 `DATA_AND_ASSET_SETUP.md`，提供合法取得的模型权重、类别映射、检索模板、词典和页面内容。源码许可证不授予这些外部素材的使用或再分发权。

使用 Python 3.11 或 3.12，创建并激活虚拟环境后执行：

```bash
python -m pip install -r ocr_prototype/requirements-web.txt
```

CPU 版 PyTorch 的下载可能较大。没有运行素材时，可先运行不依赖完整 OCR 资产的源码测试：

```bash
python -m unittest discover -s . -t . -p "test_*.py"
```

## 本地运行

提供所需素材后，在仓库根目录启动：

```bash
python ocr_prototype/serve_api.py --device cpu --host 127.0.0.1 --port 8778
```

访问 `http://127.0.0.1:8778/`；健康接口为 `/health`。模型和数据缺失时，完整识别流程不可用。此命令是启动方式说明，本次源码发布没有重新验证完整模型推理。

## 云端部署

1. 将源码与私有运行素材分别部署到服务器。密钥由服务器环境变量或私有配置系统注入，不能提交到 Git。`.env.example` 不会被 Python 自动加载。
2. 在本机回环地址运行识别后端，通过 HTTPS 反向代理提供访问；代理应配置登录保护、上传大小限制和访问日志。不直接把 8778 端口开放到公网。
3. 若后端使用 `--public-origin https://你的域名`，必须配置长度至少 32 字符的随机 `XIAZI_PROXY_TOKEN`。代理转发时覆盖 `X-Xiazi-Proxy-Token` 请求头，并将代理令牌与后端保持一致；登录校验由代理负责。
4. 若容器内必须绑定 `0.0.0.0`，同时提供明确的 HTTPS origin 与上述令牌，仅向代理网络开放端口。主机映射端口时限定回环地址，或不发布后端端口。
5. 将运行产生的 `work/` 目录放在可持久化且仅服务账号可访问的位置。上线后验证 HTTPS、登录、`/health`、检索和识读流程。

`XIAZI_DATABASE_URL` 和 `XIAZI_REDIS_URL` 留空时不启用云端历史记录与缓存；启用时分别配置 MySQL 与 Redis 连接地址。MaaS 功能需要完整配置 `XIAZI_MAAS_URL`、`XIAZI_MAAS_MODEL`、`XIAZI_MAAS_API_KEY`。这些服务的实际调用和费用需另行管理。

GitHub 公开源码不会启动服务器。比赛要求的 CodeArts 使用过程、云服务关联和云上在线演示需单独完成并留存证据；没有恢复和验证前，不使用已停服的旧地址作为 Demo。
