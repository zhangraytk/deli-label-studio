# Deli Label Studio · 实验性测试项目

面向 macOS 的独立标签编辑与打印客户端，当前目标为得力 Q1A-SS（YX / A1Z100）。**这是测试项目，不是得力官方软件；硬件新增功能尚未完成真机验收。**

## 功能

- SwiftUI 标签编辑、热敏预览、模板、图片裁切、预设库、批量计数和打印位置校正。
- 打印机控制面板：异步检查蓝牙连接与纸张 RFID 信息；查询时可以继续编辑。
- 串行打印队列：取消未发送任务，等待在途结果，分别显示已确认、待核对和已取消份数。
- 打印、查询和走纸共用进程间设备锁，避免并发操作混发数据。
- 实验性按点走纸（1–80 点是客户端限制，实际移动距离待测）。不自动重试走纸。
- Python JSON-lines 桥与本地 stdio MCP，MCP 打印默认 dry-run。

## 支持边界

| 项目 | 状态 |
| --- | --- |
| 打印协议 | 只支持已有的 96 × 224 像素捕获格式，对应当前 15 × 30 mm 标签 |
| 其他纸张尺寸 | 可编辑/导出，当前打印入口拒绝不匹配的尺寸 |
| RFID | 显示纸张尺寸、类型、型号及签名验证结果，不显示原始标签 ID |
| 按点走纸 | 已有目标协议编码证据；独立使能顺序、真实距离和固件行为待验收 |
| 浓度 | 保留抓包默认值 1；官方三档数值映射调查中，确认前不开放调节 |
| 速度 | 当前 A1Z100 的 ESC 分支没有适用命令，不提供调节 |
| 电量/开盖/缺纸 | 暂无可靠状态接口；RFID 为空不能单独证明缺纸 |
| 取消 | 清除客户端未发送任务，不能撤回打印机已收到的数据，也不是设备急停 |

设备 ACK 仅表示协议确认，实际出纸仍需观察。FD01 是设备事件，不能单独判定物理成败。图像已发出但确认丢失时不自动重发，避免重复打印。

## 运行与构建

需要 macOS 13+、Swift 5.9+ / Xcode Command Line Tools、Python 3.14 和 Pillow；查询签名还需要系统 OpenSSL。蓝牙设备应先在系统设置配对，并允许应用访问蓝牙。

```sh
python3.14 -m pip install -r requirements.txt
bash build-mac-app.sh
open 'dist/得力趣贴贴.app'
```

可以用 `DELI_PYTHON=/path/to/python3.14` 指定构建使用的 Python。源码启动：`./run.sh`；旧 Tk 界面：`./run-tk.sh`（需要 Tk）。蓝牙 helper 由构建脚本从 `analysis/mac-spp-client.m` 生成。

默认使用 [GitHub Actions](https://github.com/zhangraytk/deli-label-studio/actions) 验证并生成测试 ZIP；不创建正式 Release。ZIP **不含 Python 运行时**，日常 Finder 启动默认需要 `/opt/homebrew/bin/python3.14` 与 Pillow。不是可直接在任意 Mac 安装的独立发行版，也未签名公证；临时签名只用于本地完整性检查。

## 测试

测试分类、执行方式和真机验收表见 [docs/TESTING.md](docs/TESTING.md)，实施状态见 [docs/PLAN.md](docs/PLAN.md)。

```sh
DELI_SKIP_TK_TESTS=1 DELI_SKIP_SWIFT_TESTS=1 python3.14 tests/run_tests.py
```

完整 macOS Actions 会运行 Swift 预设持久化检查并构建原生应用；自动化设备传输采用模拟，不会打印或移动纸张。

## 源码范围

公开仓库包含客户端自有实现、必要的蓝牙 helper 源码及测试。不包含原 APK、DEX/反编译源码、第三方官方贴纸、原始蓝牙抓包、设备记录、构建缓存和会话文件。缺少官方图片时使用内置符号和模板回退；已有本地素材不会被删除。

协议依据和实验边界见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。
