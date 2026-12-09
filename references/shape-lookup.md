# 查询形状、已有供体和离线预览能力

准备从「基础 → 形状」选件、遇到重名卡片或考虑用一件异形件替换多块时，运行 `scripts/shape_lookup.py`。脚本只用 Python 标准库。所有机器均可查询随技能分发的实测菜单。装有客户端时，还可读取发行配置和指定账号的原生供体。

## 在任意电脑查菜单、尺寸和预算

在技能目录运行以下命令。输出直接读取[基础形状实摆尺寸与单件占用](basic-shape-measurements.md)，覆盖该次实测的全部 50 张菜单卡。

```text
python -B -X utf8 scripts/shape_lookup.py --menu
python -B -X utf8 scripts/shape_lookup.py --menu --name 方圆环
python -B -X utf8 scripts/shape_lookup.py --menu --name 圆柱体
python -B -X utf8 scripts/shape_lookup.py --menu --index 44
```

`menu_index` 对应菜单顺序，`measured_cost` 是独立默认实例的实测单件占用，`unit_size_xyz` 和 `stretched_size_xyz` 分别返回原始、拉伸后的三个轴向尺寸。`measurement_context` 和 `conditions` 记录测量日期、缩放和旋转，以及默认属性等适用条件。做预算时，将各形状数量乘对应实测单价后求和。碰撞、组装或文本属性发生变化时，在目标地图复核总占用增量。

`--name` 优先匹配完整卡名，再尝试名称前缀。`圆柱体` 同时命中第 8 和 44 项，两行都保留缩略图朝向；`文本` 命中文本控件，`人字形` 命中人字形1及人字形2。`--index` 可以选中其中一张卡。查无结果时返回空的 `matches` 和退出码 2。

## 本机离线试用

下列 PowerShell 示例中，`$skillDir` 指向本机的技能目录，`$gameRoot` 指向本机已安装的 QQ 飞车客户端。也可把配置文件 `aurora3d_item_config.json` 的路径直接作为第一个参数。

```powershell
$lookup = Join-Path $skillDir 'scripts/shape_lookup.py'
python -B -X utf8 $lookup $gameRoot --name '圆柱体'
python -B -X utf8 $lookup $gameRoot --template 'UGC_Base_027'
```

省略筛选项会列出主、次分类均为 1，且同时带有 `basicshapes,ugc,static` 标签的条目。`--include-other` 还会列出同分类中缺少这组标签的记录，便于做版本盘点。配置有记录说明它是候选资产；界面是否展示、当前位置、颜色、碰撞与实际占用分别核对。名称按完整文案匹配，重名返回全部，模板 ID 支持忽略大小写。已知旧版 004 的配置文案存在异常，查「半球体」也会命中，返回的 `name` 始终保留配置原文。

在有 46 项静态形状的已核对版本，查「圆柱体」会得到下面两项。

| 配置名 | 模板 | 配置 ID | 随技能附带供体 | 已实现离线网格 |
| --- | --- | --- | --- | --- |
| 圆柱体 | UGC_Base_008 | 10008 | 是 | 是 |
| 圆柱体 | UGC_Base_042 | 10044 | 否 | 否 |

## 找原生供体

用 [本地原生组合](native-groups.md) 的卡名核对方法确定账号目录 `$accountDir`，再运行以下命令。

```powershell
python -B -X utf8 $lookup $gameRoot --template 'UGC_Base_017' --library $accountDir
```

- `bundled_donor` 读取本技能随附样本。为真时，制作脚本可从样本调取该模板。
- `local_export` 只有指定账号库时才有值。`exported_cards` 统计有该模板的可读卡片，包含旧版和复杂组。`first_export` 指向一张可供核查的卡。
- `usable_static_cards` 是可直接交给当前 `native_card.py --from-card` 的静态供体数量；`first_donor` 是第一张这类卡相对账号目录的路径。优先按目标材质和碰撞状态核对供体。当只有导出记录时，可在编辑器中导出该形状的干净单件样本。
- `offline_preview_mesh` 表示该模板在随包离线渲染器中是否有网格实现。实际渲染还会核对资源引用、材质和组变换。原生供体可以用于制卡；超出离线渲染覆盖的形状，使用游戏实摆确认外形。
- `optional_approximate_mesh` 为真时可生成带标识的[轮廓近似预览](approximate-shapes.md)。此类包括圆台、梯台、四棱锥、圆锥、半球体、水滴形、圆环、1/2圆环及1/4圆环。制卡时仍需要真实原生供体。
- `config_weight` 是配置权重。地图占用按对应碰撞状态、组合方式和放置前后的编辑器读数核实。`cards_skipped` 大于零时，有部分卡片未能读取，无命中仅代表已读范围。

正常命中返回码为 0，查无结果为 2，配置或输入错误为 1。新版本的候选总数和匹配结果以当前配置为准。
