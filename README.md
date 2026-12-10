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
    --anchor 'rules/*.json' --anchor 'src/*.py'
```

- `--signature`：重放后必须逐字节一致的文件（glob，可多次）。不指定则产物里的全部文件都是签名文件。
- `--anchor`：判据锚点（相对源码根）。规则或代码改了，验证时会报漂移。
- 大文件（PNG/SVG 等可再生品）默认不封，胶囊只装事实源与哈希。

未提供 `--signature` 时会自动读 `<out>/recipe.json`——第 1 步做过就不用再传。

### 3. verify — 验真

```bash
python -m capsule.cli verify report.capsule --anchors
```

逐文件 SHA-256 比对，报缺失/篡改；`--anchors` 额外检查当前规则/代码是否漂移。

### 4. replay — 重放

```bash
python -m capsule.cli replay report.capsule --work-dir /tmp/replay
```

胶囊内有 `source.zip`（封存时的源码快照）就在快照里重跑；否则用 `--root` 指定仓库。
生成器命令里的 `{{OUT}}` 会换成新的工作目录，不覆盖原产物。重放后只比对签名文件——
时间戳日志之类的无关变化不会让复现失败。

## 诚实边界（设计上不做的事）

- **配方不完整就拒绝重放**：没配方、或配方是推断出来的，`replay` 直接返回
  `配方不完整`，绝不退回近似生成再声称复现成功。
- **工作区不干净会告警**：源码快照取 `HEAD`，而封存时可能有未提交改动，
  胶囊里会写 `warnings`，不会假装两者一致。
- **Git Bash 路径改写会报错**：`D:/x` 被 MSYS 改成 `D;C:/...` 时直接拦截，
  否则会封进一条永远找不到文件的假配方。
- **签名文件由用户声明**：内核不假设产物叫什么，代码、报告、图纸都能用。
  你声明哪些文件必须一致，它只对这些文件负责。

## 判据测试

```bash
python -m pytest tests -q    # 12 项：哈希/glob、篡改、推断配方拒绝重放、
                              # run 捕获与失败如实记账、签名比对、锚点漂移
```

## 实测记录

| 场景 | 结果 |
| :--- | :--- |
| CLI 全链路 run→pack→verify→replay | `ok=true`，签名 1 项哈希一致，锚点无漂移 |
| 封存时产物 a=1、重放生成器出 a=2 | `ok=false`，报「哈希不同」 |
| 篡改胶囊内文件 | `ok=false`，报具体路径 |
| 无配方胶囊 | `replay` 返回「配方不完整」，不执行生成 |

## 缘起与路线

从 `score-universal-ir`（55 声部交响乐自动生成与出版）里抽象出来。
该项目的产物是同源编译的：一份曲式计划 → 55 份分谱 + 4 册总谱 + MusicXML + PDF，
且每次生成留下审计、美学、账本。这套「可判定、可交付、可追责」的机制与领域无关，
故独立成通用工具。

下一步：渲染参数入囊（页面开本/导出参数）、跨机器环境锚定（依赖版本）、
以及 OneFact（API 规格 → SDK + 测试 + changelog 同源编译）复用同一内核。

MIT License.
