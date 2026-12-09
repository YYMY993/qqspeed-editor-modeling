# QQ 飞车编辑器建模

**当前版本为 `2026.12.09`。** 这个 Codex skill 用 QQ 飞车地图编辑器 IDC 构建区的原生组件搭建建筑、环境、道具和二维人物。它可以生成可复用的组合卡，从导出的文件渲染多个角度，并比较两种拼法的占用与外观。

## 本版更新

- 新增七组赛道物件的实搭案例。校园钟楼把玻璃接头藏进窗间墙，估算占用从 6,880 降至 2,860，六组离线对照图逐像素相同。粉兔删掉四块眼神光只省 120，表情却发生变化，因此保留高光。案例记录原图可见的特征、样件的拆法与测量范围。[七类实搭案例](references/track-exemplar-study.md)
- 「基础 → 形状」可离线查询 50 项菜单卡的名称、单件实测占用和尺寸。每项均有原始比例、非等比缩放和旋转后的编辑器实拍。离线预览现支持第 24 项「1/4 薄圆筒」，可以检查四段拼成椭圆框后的接缝与孔径。[形状图鉴](references/basic-shapes.md) · [三态实拍](references/basic-shapes-live.md) · [薄圆筒的摆法](references/approximate-shapes.md)
- 各类作品都可从两份原生文件用同一机位核对减件效果。比较描边、门洞、眼神、文字等关键特征，并区分单件估算和目标地图的实摆增量。[占用优化与验收](references/optimization-quality.md)

## 安装

首次安装时，在 Windows PowerShell 运行以下命令。

```powershell
$skillBase = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
$skillDir = Join-Path $skillBase 'skills/qqspeed-editor-modeling'
git clone https://github.com/YYMY993/qqspeed-editor-modeling.git $skillDir
```

通过 Git 安装过的用户，先运行上面两行路径设置，再用 `git -C $skillDir pull --ff-only` 更新。如有本地改动，先保留自己的修改。也可从仓库的 **Code → Download ZIP** 下载，解压后把含 `SKILL.md` 的目录命名为 `qqspeed-editor-modeling`，放进 Codex 的 `skills` 目录。安装或更新后，在新对话输入 `$qqspeed-editor-modeling`。

## 一分钟离线测试

形状查询只需 Python 3.12 标准库，可以在未启动游戏时运行。沿用上面的 `$skillDir`。

```powershell
python -B -X utf8 (Join-Path $skillDir 'scripts/shape_lookup.py') --menu --index 24
```

预期会看到菜单总数 50，以及第 24 项 `1/4薄圆筒`、模板 `UGC_Base_022b` 和单件实测占用 20。要运行完整自检，在同一 Python 环境安装 NumPy 和 Pillow 后执行以下命令。

```powershell
python -B -X utf8 (Join-Path $skillDir 'scripts/selftest.py')
```

成功时输出以 `PASS:` 开头。自检在临时目录生成门廊样例、回读原生几何，验证二维拟合、预算、渲染和重复安装。也可以把下面这句话发给新对话直接试用。

> 用 $qqspeed-editor-modeling 离线查一下「基础 → 形状」第 24 项的名称、模板和占用，再用自带的门廊样例生成正面和斜侧预览，把两张图给我看。

## 连接编辑器

现场工具使用 Windows、64 位 Python 3.12、Codex CLI 和当前用户的 QQ 飞车构建区。MCP 可读取面板，也可按卡名准备一次拖放并读取结果，实际写入取决于窗口状态和权限。需要连接编辑器时，按[安装与自检](references/setup.md)启用本地 MCP。制作、加入组件库、放入地图分别按本次委托执行。[技能说明](SKILL.md) · [操作与恢复](references/operations.md)
