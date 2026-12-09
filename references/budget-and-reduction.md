# 给目标占用制作和减件

对所有类型的作品，预算达标后还要按[通用外观与用途验收](optimization-quality.md)比较认可稿与候选。超限、明显退化或缺少关键视角证据时保留原稿。

把用户给的每款或整组上限直接填进草案，如 `"budget": {"limit": 2000}`。制卡时按模板和碰撞设置列出件数、采用的单价及小计。已确认模板编号的基础件自动匹配[单件实测表](basic-shape-measurements.md)。脚本会在写出超预算的卡片前停止。用于估价的默认单摆基准，在改碰撞或合组后仍需用目标地图读数复核。

## 查一份已有草案或成品

```powershell
python -B -X utf8 scripts/shape_budget.py plan.json --limit 2000
python -B -X utf8 scripts/shape_budget.py component.json --limit 2000
```

查看 `rows` 可逐项定位占用。`default_single_rate` 是默认单件基准，`requested_unit_rate` 是草案填写的单价，`unit_rate` 是这次实际用于估算的值。已知形状的手填低价缺少同条件证据时，会沿用单摆基准；高价可用作预留。未知资产需单独给出暂估单价或校准数据。成功、估算超限和输入有误的退出码分别为 0、2、1。

有同一模板、相同碰撞设置的单独校准样本时，把下述字段写入草案的 `budget`，或另存为 JSON 通过 `--budget-file` 传给查询工具。以下是字段示例，示例数字仅用于演示。

```json
{"limit":2000,"rate_evidence":{"UGC_Base_001":{"source":"同版测试图中十个相同无碰撞方块的前后读数","count":10,"map_delta":100,"collision":false}}}
```

计价使用 `map_delta / count`。显式开启和关闭碰撞分别使用 `true`、`false`。当草案中沿用供体碰撞时，校准记录仍填实际开关值；制卡器从所选供体读回该开关，查询自定义供体的草案时传入相同的 `--from-card`。模板相同但设置不同的批次分开计价。多种形状的合组读数可以验证这一整组的总占用；由单次总数无法拆出每种形状的单价。

## 优化一份已经认可的二维原生草案

手上已有正面造型时，先试减少已有图层。下例保护名字中含“眼”或“嘴”的原生零件，可按当前角色重复传 `--keep`。新件名与原作者的分层命名均可使用。

```powershell
python -B -X utf8 scripts/simplify_flat_plan.py old.plan.json --reference-card approved/component.json --name "人物精简版" --limit 2000 --keep 眼 --keep 嘴 --output reduced.plan.json --report reduction-report.json
python -B -X utf8 scripts/native_card.py reduced.plan.json --output model/component.json
python -B -X utf8 scripts/native_preview.py model/component.json --view front --output model/front.png
python -B -X utf8 scripts/native_preview.py model/component.json --view angle --output model/angle.png
```

适用输入是用显式纯色的薄方块、正对镜头的圆盘和三角端面组成的分层草案。脚本按原生形状计算正面投影与遮挡，把被后续图层盖住的部分纳入减件判断，保留指定构件。加 `--refit-colors` 时，允许未锁定的构件改用旧卡同一可见区域已有的颜色。剪影重合度对比旧草案和精简草案的正面投影外形；五官与衣褶还要看原生文件重读的正面、斜侧图。立体角色、透明材质和换视角才能辨认的结构应按三维模型优化。只有参考图片时使用[从参考图拟合混合构件](mixed-2d.md)。

同一深度存在异色构件重叠时，脚本会列出两件名称，请依据原设计先分清前后。验收要同时看轮廓损失、前景中与旧稿完全同色的比例、颜色误差和预览图。对比两份成品时，给两次 `native_preview.py` 都传 `--frame-from old-component.json`、相同视角和图片尺寸，可固定画幅、像素比例及观察方向。PNG 会记录源文件和取景参考的 SHA-256。

输入可能已被减件时，用 `--reference-card` 指定上次认可的原生卡。工具会在正面、斜侧的两种图像尺寸复核可见材质与渲染像素。退出码 0 表示该工具的预算和固定机位严格检查通过，再按通用标准检查玩家能看到的其他角度和具体用途。2 表示受保护的件无法满足预算，3 表示只能作为候选复核，两者均不生成正式输出。要查看差异，可在同一命令显式添加 `--candidate-output trial.plan.json`，仅对返回 3 的候选有效。1 表示输入或运行错误。轻微像素差异可以用[通用验收方法](optimization-quality.md)结合实际观看尺度判断。
