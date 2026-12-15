# 测试项目与验收清单

本仓库为实验性测试项目。自动化通过不等于真机验收，CI 不连接打印机、不消耗耗材。

## 自动化测试项目

| 分类 | 文件/入口 | 检查内容 |
| --- | --- | --- |
| 队列控制 | `tests/test_print_queue.py` | 任务串行、并发提交、取消在途/渲染/等待、重复取消、恢复提交、计数一致、未知结果不重发、FD01 退避 |
| 设备控制 | `tests/test_printer_controls.py` | 走纸参数和默认 dry-run、设备互斥、查询失败、后台响应、目标设备匹配、协议命令 |
| 跨进程传输 | `tests/test_transport_session.py` | CLI 与 GUI 共用锁、父子进程继承、超时后锁存续、独立入口排他 |
| 取消时序 | `tests/test_cancel_epoch.py` | 取消使尚未入队请求失效、旧取消请求不影响新批次、未确认浓度拒绝 |
| 打印与 MCP | `tests/test_core.py`, `tests/test_labelprinter.py` | 预览尺寸、ACK 与 FD01、默认不打印、stdio 工具契约 |
| 画布与图像 | `tests/test_canvas.py`, `tests/test_image_processing.py` | 模板、旋转、裁切、二值化、撤销重做、离线设备列表解析 |
| 批量与位置 | `tests/test_counter_printing.py` | 独立计数器序列、冻结快照、重试使用同一栅格、位置补偿 |
| 桥接与预设 | `tests/test_swift_bridge.py` | JSON-lines 入口、错误恢复、状态不污染画布、预设持久化 Swift 检查 |
| 旧界面 | `tests/test_gui.py` | Tk 控件和事件处理，需要 Tk/显示环境 |
| 原生构建 | `.github/workflows/test.yml` | macOS Swift release、Objective-C helper、应用打包和 ZIP artifact |

离线 Python 回归（不编译、不打开 Tk）：

```sh
DELI_SKIP_TK_TESTS=1 DELI_SKIP_SWIFT_TESTS=1 python3.14 tests/run_tests.py
```

完整 macOS 检查：

```sh
DELI_SKIP_TK_TESTS=1 python3.14 tests/run_tests.py
```

只有不具备 Tk/显示服务时才设置 `DELI_SKIP_TK_TESTS=1`；不具备 Swift/macOS 工具链或只验证 Python 时设置 `DELI_SKIP_SWIFT_TESTS=1`。跳过项目不能计为通过。

## 真机验收（待执行）

前置：确认 Q1A-SS 型号、蓝牙配对和授权、纸张装好；保存当前标签。先读取状态，再单次执行测试并观察打印机，不批量试错。

- [ ] 电源关闭、未配对、蓝牙权限拒绝：显示错误，界面继续响应。
- [ ] 查询纸张：核对尺寸、型号、类型与装纸一致；空/损坏 RFID 不误报就绪。
- [ ] 查询进行中继续编辑；打印与走纸不能并发插入查询。
- [ ] 以默认浓度打印一张 15 × 30 mm 标签，目视确认内容、方向及位置。
- [ ] 批量打印时取消：后续未发送任务停止，当前一份可能出纸；计数准确。
- [ ] 取消后重新提交一份可正常打印，编号与标签快照正确。
- [ ] 测试断连/FD01：已发送但未确认的标签不得自动重打。
- [ ] 实验性走纸一次：先用 8 点，记录实际移动方向、距离、ACK、灯态及前后 RFID；无响应时先检查位置，不能盲目重复。
- [ ] 确认官方浓度三档映射，再开放并逐档比对；当前不开放。
- [ ] 从 Actions ZIP 解压，在满足 Python/Pillow 前提下用 Finder 启动，检查蓝牙授权和所有控制面板控件。

完成真机测试时记录系统/固件版本、提交 SHA、纸张规格、动作及实际效果。设备标识、完整 RFID、原始抓包等保留本地，不上传公开仓库。
