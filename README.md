# CC-Switch Codex Adapter

将 OpenAI Responses API 请求（Codex CLI 使用）转换为 Chat Completions API 请求，通过 CC-Switch 路由到上游模型。支持流式 SSE、工具调用，零外部依赖（仅标准库）。

## 配置

所有适配器定义在 `config.json` 中，新增或修改模型只需编辑配置文件：

```json
{
  "adapters": [
    {
      "name": "minimax",
      "aliases": ["mm"],
      "port": 18661,
      "upstream": "https://api.minimaxi.com/v1",
      "model": "MiniMax-M2.7",
      "model_map": {
        "gpt-4o": "MiniMax-M2.7",
        "o3": "MiniMax-M2.7"
      }
    }
  ]
}
```

### 字段说明

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | 是 | 适配器名称，用于命令行指定 |
| `aliases` | 否 | 名称缩写，如 `["mm"]` |
| `port` | 是 | 监听端口 |
| `upstream` | 是 | 上游 API 基础 URL |
| `model` | 是 | 默认模型名称（映射未命中时使用） |
| `model_map` | 否 | 模型名称映射，将请求中的模型名转为实际模型名 |

## 快速启动

### Windows CMD

```cmd
start.bat            :: 启动所有适配器
start.bat mm         :: 只启动 minimax
start.bat ds glm     :: 启动 deepseek 和 glm
stop.bat             :: 停止所有适配器
```

### Git Bash / Linux / macOS

```bash
./start.sh              # 启动所有适配器
./start.sh mm           # 只启动 minimax
./start.sh ds glm       # 启动 deepseek 和 glm
./stop.sh               # 停止所有适配器
```

### 直接使用 Python

```bash
python launch.py start          # 启动所有
python launch.py start mm glm   # 按名称/别名启动
python launch.py stop           # 停止所有
python launch.py list           # 查看配置
```

## 手动启动单个适配器

```bash
python adapter.py --port 18661 --upstream https://api.minimaxi.com/v1 --model MiniMax-M2.7
```

### 参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--host` | 127.0.0.1 | 监听地址 |
| `--port` | 18666 | 监听端口 |
| `--upstream` | (无) | 上游 API 基础 URL |
| `--model` | (无) | 覆盖请求中的模型名称 |
| `--route` | (无) | 模型前缀路由，可重复指定 |
| `--log-file` | (无) | 日志输出到文件 |

## API

### GET /health

健康检查。

### GET /v1/models

返回可用模型列表。

### POST /v1/responses

Responses API 入口，自动转换为 Chat Completions 请求转发到上游。

## 日志

日志文件位于 `logs/` 目录：

```
logs/adapter_18661.log
logs/adapter_18662.log
logs/adapter_18663.log
```

## 配合 Codex CLI 使用

将 Codex CLI 的 API 地址指向本地适配器即可：

```bash
export OPENAI_BASE_URL=http://127.0.0.1:18661
```
