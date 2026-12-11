# Capsule — AI 产物复现胶囊

> 把「它怎么来的」和「它是什么」封在一起。半年后换台机器，还能原样再出一份。

## 一句话

AI 产物交付时，人们保存结果（PDF、代码、设计稿、乐谱），不保存生成配方。
模型下线、脚本改版、判据换档之后，「再出一份一模一样的」做不到。
Capsule 把**生成命令 + 事实源 + 判据锚点 + 产物哈希**封成一个可验证、可重放的 zip。

和相邻工具的区别：C2PA 回答「这是什么」，Spec Kit 回答「规格是什么」，
CertOps 回答「谁签了字」；Capsule 回答「怎么再造一份」。

## 安装

零外部依赖，Python 3.10+ 即可：

```bash
git clone https://github.com/yimeng2026/ai-capsule.git
cd ai-capsule
```

## 四步

### 1. run — 生成时自动捕获配方

```bash
python -m capsule.cli run --out artifacts/report -- \
    python tools/make_report.py --out artifacts/report --title 季度报告
```

`run` 干三件事：执行命令、把命令里的输出目录换成 `{{OUT}}` 占位符、把配方写进
`<out>/recipe.json`。**配方是机器捕获的，不用人肉回忆当时敲了什么。**

### 2. pack — 封存

```bash
python -m capsule.cli pack artifacts/report -o report.capsule \
    --signature 'result.json' \
    --anchor 'rules/*.json' --anchor 'src/*.py' \
    --param 'config/page.json' --dep-file requirements.txt
```

- `--signature`：重放后必须逐字节一致的文件（glob，可多次）。不指定则产物里的全部文件都是签名文件。
- `--anchor`：判据锚点（相对源码根）。规则或代码改了，验证时会报漂移。
- `--param`：**生成参数**（相对产物目录，如页面开本、导出 DPI、配置 JSON）。自动进签名，
  重放时先还原到输出目录再跑生成器——`{{OUT}}/config/page.json` 这类配方换机器也读得到当时的配置。
- `--dep-file`：依赖声明文件（相对源码根）。不给则自动探测 `requirements.txt` / `pyproject.toml`
  / `poetry.lock` / `uv.lock` 等。封存时记下 Python 版本、平台、依赖版本快照。
- 大文件（PNG/SVG 等可再生品）默认不封，胶囊只装事实源与哈希。

未提供 `--signature` 时会自动读 `<out>/recipe.json`——第 1 步做过就不用再传。

### 3. verify — 验真

```bash
python -m capsule.cli verify report.capsule --anchors --env
```

逐文件 SHA-256 比对，报缺失/篡改；`--anchors` 额外检查当前规则/代码是否漂移；
`--env` 比对运行环境。环境漂移分两级：**关键漂移**（Python 主/次版本、实现、
显式声明的依赖版本变了）会让 `ok=false`；**信息性差异**（patch 版本、操作系统、
CPU 架构、未声明依赖的缺失）只进 `envNotes`，不阻塞——换机器本来就不同。

### 4. replay — 重放

```bash
python -m capsule.cli replay report.capsule --work-dir /tmp/replay
```

胶囊内有 `source.zip`（封存时的源码快照）就在快照里重跑；否则用 `--root` 指定仓库。
生成器命令里的 `{{OUT}}` 会换成新的工作目录，不覆盖原产物。封存时声明的 `--param`
参数会先还原到输出目录。重放后只比对签名文件——时间戳日志之类的无关变化不会让
复现失败；环境差异记在报告 `environment` 里如实显示，但不改变 `ok`。

## 诚实边界（设计上不做的事）

- **配方不完整就拒绝重放**：没配方、或配方是推断出来的，`replay` 直接返回
  `配方不完整`，绝不退回近似生成再声称复现成功。
- **工作区不干净会告警**：源码快照取 `HEAD`，而封存时可能有未提交改动，
  胶囊里会写 `warnings`，不会假装两者一致。
- **Git Bash 路径改写会报错**：`D:/x` 被 MSYS 改成 `D;C:/...` 时直接拦截，
  否则会封进一条永远找不到文件的假配方。
- **签名文件由用户声明**：内核不假设产物叫什么，代码、报告、设计稿都能用。
  你声明哪些文件必须一致，它只对这些文件负责。
- **生成参数自动随胶囊走**：`--param` 声明的文件强制进签名，换机器重放前先还原到输出目录。
  页面开本、导出 DPI 这类「决定产物长什么样」的配置不会落在旧机器上。

## 环境锚定：什么算漂移，什么不算

跨机器复现的环境几乎必然不同。Capsule 把差异分成两级，避免「噪声让复现永远失败」：

| 级别 | 判据 | 后果 |
| :--- | :--- | :--- |
| 关键漂移 | Python 主版本 / 次版本、实现（CPython/PyPy）、显式声明的依赖版本 | `verify --env` → `ok=false` |
| 信息性差异 | Python patch、操作系统/版本、CPU 架构、未声明依赖缺失 | 只进 `envNotes` / `environment.notes` |

判定基准是**封存时实际装的版本**，不是声明里的范围符（`>=`、`~=`）——
声明写了范围，但当时装的是 2.31.0、现在装 2.28.0，仍算漂移。

## 判据测试

```bash
python -m unittest discover -s tests -v    # 23 项，零外部依赖
# 或 python -m pytest tests -q（若已装 pytest）
```

覆盖：哈希/glob、篡改、推断配方拒绝重放、run 捕获与失败如实记账、签名比对、
锚点漂移，以及环境漂移分级、参数入囊/篡改检测/重放还原。

## 实测记录

| 场景 | 结果 |
| :--- | :--- |
| CLI 全链路 run→pack→verify→replay（带 `--param`/`--env`/`--anchors`） | `ok=true`，签名 2 项一致，`parametersRestored=["render.json"]`，环境无漂移 |
| 封存时产物 a=1、重放生成器出 a=2 | `ok=false`，报「哈希不同」 |
| 篡改胶囊内文件 / 参数文件 | `ok=false`，报具体路径 |
| Python 次版本漂移（`verify --env`） | `ok=false`，`envDrift` 报「次版本」 |
| patch 版本 + CPU 架构变化 | `ok=true`，差异进 `envNotes`（不阻塞） |
| 无配方胶囊 | `replay` 返回「配方不完整」，不执行生成 |

## 缘起与路线

从 `score-universal-ir`（55 声部交响乐自动生成与出版）里抽象出来。
该项目的产物是同源编译的：一份曲式计划 → 55 份分谱 + 4 册总谱 + MusicXML + PDF，
且每次生成留下审计、美学、账本。这套「可判定、可交付、可追责」的机制与领域无关，
故独立成通用工具。

## 路线

- [x] v1.0 配方捕获 + 签名重放 + 判据锚点
- [x] v1.1 生成参数入囊 + 跨机器环境锚定（本次）
- [ ] OneFact：API 规格 → SDK + 测试 + changelog 同源编译，复用同一内核。
  Capsule 封的是「一次性产物」；OneFact 要封的是「持续演进的契约」——
  规格改一行，SDK/测试/文档同步重编，并对每个版本留下可复现胶囊。

MIT License.

## 🔗 关联项目（千界花园）

| 项目 | 关系 |
|---|---|
| [garden-benchmark](https://github.com/yimeng2026/garden-benchmark) | 可审计基准集 |
| [PFE](https://github.com/yimeng2026/PFE) | 精密拟合工程 |

**完整目录**：[garden-index](https://github.com/yimeng2026/garden-index)

---

**跨线连接层**：[映射表](https://github.com/yimeng2026/garden-crosswalk) · [领域模板](https://github.com/yimeng2026/garden-templates) · [端到端演示](https://github.com/yimeng2026/garden-demo) · [总索引](https://github.com/yimeng2026/garden-index)
