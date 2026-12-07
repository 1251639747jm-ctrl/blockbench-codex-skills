# Codex 工具接口

以下命令由 Codex 运行。示例假定当前目录为本技能的安装目录；输入、工作目录、端口、输出路径由本次任务确定。多次尝试使用不同的输出路径。模型和插件图层落在工作副本中。

## 环境

```text
python scripts/colorwork.py doctor
python scripts/colorwork.py doctor --plugin-dir "本机的插件目录"
```

Python 3.10+。纹理和减块使用 NumPy、Pillow，面板另需 Shapely 2；接缝审计仅需标准库。原生适配使用 Node 22+ 与 Blockbench 桌面版。doctor 输出当前解释器、模块可用性、可执行程序及找到的插件文件。若默认目录未发现脚本，可检查已安装的 Blockbench 动作、项目使用的插件目录，或传入已知本地路径。就绪状态以实际执行结果为准。

## 面板、花纹与共边

```json
{"name":"蓝纹护片","outer":[[0,0],[8,0],[10,4],[8,9],[1,8]],"holes":[[[3,3],[5,3],[5,5],[3,5]]],"origin":[0,0,0],"u":[0.6,0,0.8],"v":[0,1,0],"thickness":0.7,"rim_width":0.48,"tolerance":0.07,"base":"#486ab3","rim":"#c49a4c","budget":100}
```

```text
python scripts/colorwork.py panel panel.json --out panel.bbmodel --seams seams.json
python scripts/colorwork.py seams panel.bbmodel seams.json --report seam-check.json
python scripts/colorwork.py reduce solid.bbmodel --protect seams.json --out reduced.bbmodel
```

- `panel` 的输入是同平面简单多边形。二维点依次沿外缘或孔边排列，单位与模型一致。`u,v` 是世界坐标中的正交单位向量，交叉积指向外侧。轮廓从基准面向内生厚，内部填块轻微内收以显出包边。`rim_width` 为目标边宽，窄角会收窄。工具依据容差拟合矩形，汇报未覆盖面积、孔内侵入面积、外溢面积及块数；超预算会报错。曲面按不同截面分件；由 Codex 依据参考追踪形状。
- 输出是带嵌入纯色图集、分组和零件 UUID 的独立自由格式 BBModel。并入宿主时保留世界变换，重映射图集索引与 UV；多件用不同名称。镜像后重新检查法线与实际边。需要齐平镶嵌时针对基体安排层高并复查近景。
- 接缝清单格式为 `{"rotation_order":"ZYX","tolerance":0.000001,"seams":[{"id":"折点","a":"UUID-A","b":"UUID-B","edge_a":[1,5],"edge_b":[0,4],"expected_edge":[[0,0,0],[0,0,1]]}]}`。角点索引二进制位 1/2/4 分别选择 X/Y/Z 的上界。报告包含世界端点、实际误差和输入指纹。返回码 0 表示声明的边通过、1 表示超差、2 表示输入有误。
- `reduce` 在静态单图集纯色版本上合并同组、同名、同旋转且属性一致、六面同材质、共完整端面的长方体。按模型单位以 1e-9 核对相邻端面及截面。可用 `--protect` 跳过接缝锚点，输出删除 UUID 到存留 UUID 的映射。已精简模型可能返回 0。跨材质、转折处及近似合并由 Codex 另作形状比较。

## 默认交付图集

默认尺寸为 **32×32**。面板的可选 `texture_size` 可随用户要求覆盖。平色面共用色格，重复花纹共用纹样岛。

```text
python scripts/colorwork.py pack baked.bbmodel --out final.bbmodel
python scripts/colorwork.py check-size final.bbmodel
```

两个命令的 `--size` 默认为 32。只有输入的所有图层在对应区域都可复用时，`pack` 才合并纹样。无法无损装入时，按目标像素网格手工重绘细纹、分配 UV，再运行 `check-size`。它检查工程、纹理与活动及隐藏图层的实际 PNG 尺寸，并逐面核对纹理引用和 UV 边界。

## 独立 UV 工作底稿与烘焙

下面的密度和上限用于逐面烘焙的中间文件。完成后执行上面的交付图集步骤。

```text
python scripts/colorwork.py prepare solid.bbmodel --density 8 --max-size 4096 --out flat.bbmodel
python scripts/colorwork.py bake flat.bbmodel --density 8 --recipe recipe.json --out baked.bbmodel
python scripts/colorwork.py verify baked.bbmodel --density 8 --baseline solid.bbmodel --recipe recipe.json
```

`prepare` 从一个可见、导出的静态 Cube 装配取样，要求独立面 UV 和一张内嵌的不透明 PNG，每个已启用面各自为纯色。可接受不同面取不同颜色。输入已有绘制渐变、动画纹理、分层图集、Box UV、非单位拉伸或膨胀时先取适用的纯色副本。输出面之间留一纹素扩色区，用纹理实际像素与世界边长检查密度。以实际纹素密度和硬性图集上限决定可装入的面数。

从 prepare 返回的实际底色建立本项目的材质配方。按参考设置光向与色数，各材质可以共享阶色。保留平色的材质给一个阶色即可。`profiles` 可省略，此时仅由面向、投影阴影和材质色阶产生明暗。以下示例演示额外的定向与环形渐变参数，数值仅对应示例的色彩和尺度。

```json
{
  "limit": 8,
  "light": [-0.42, 0.78, 0.47],
  "materials": {
    "#486ab3": ["#192b52", "#304a82", "#486ab3", "#96c5ef"],
    "#c49a4c": ["#78552e", "#c49a4c", "#d8b86a", "#fff0a6"]
  },
  "profiles": {
    "#486ab3": {"mode":"band","axis":[0,1,0],"range":[0,9],"strength":0.8},
    "#c49a4c": {"mode":"ring","axes":[0,1],"center":[4,4,0],"angle":125,"strength":0.7}
  }
}
```

`light` 是指向光源的世界向量。`band.range` 使用沿轴投影后的模型单位；`ring.center` 使用世界三维坐标，`axes` 为测角平面，`angle` 单位是度。根据目标材质和尺寸选定参数。离线烘焙使用方向光深度图，生成面向明暗、遮挡和材质渐变，并量化到该材质的阶色。烘焙的世界光照对应模型当前静态姿态。输出 BBModel 内嵌原色及结果图层。verify 核对每面的原材质对应阶色、几何属性、层级、像素密度、独立岛及留边，并报告实际用色。

## Blockbench 原生插件与四视图

用独立临时配置目录启动桌面 Blockbench，参数为 `--user-data-dir=<新目录> --remote-debugging-address=127.0.0.1 --remote-debugging-port=<本地空闲端口>`。Windows 可用 Start-Process 并使用隐藏窗口。等待端口就绪。下面 9237 仅为示例。工具限本机桌面渲染页。inspect 只读，生成命令要求空白实例并在结束时关闭自己打开的模型标签。任务结束后关闭本次启动的实例。

```text
python scripts/colorwork.py native inspect --port 9237
python scripts/colorwork.py native palette --port 9237 --spec gradients.json --out swatches.json --gradient "colour_gradient_generator.js"
python scripts/colorwork.py native shade --port 9237 --model flat.bbmodel --recipe recipe.json --out-dir stages --workshop "basecolor_workshop.js"
python scripts/colorwork.py bake flat.bbmodel --density 8 --recipe recipe.json --native stages --out native-baked.bbmodel
python scripts/colorwork.py verify native-baked.bbmodel --density 8 --baseline solid.bbmodel --recipe recipe.json
python scripts/colorwork.py native views --port 9237 --model native-baked.bbmodel --out-dir views
```

- `gradients.json` 示例为 `[{"name":"铜金","low":"#78552e","high":"#fff0a6","count":4}]`。命令返回插件实际生成的色阶并恢复实例之前的调色板。Codex 将选用的阶色放入 recipe.materials；已装载对应动作时可省略插件路径。
- `shade` 驱动本地底色工作坊的铺色和细化步骤，输出 basic.png、refined.png 和 receipt.json。合成阶段核对模型、配方、两张 PNG 的 SHA-256。输出工程含固有色、插件铺色、插件细化与最终限色四层。插件动作或界面版本不兼容时记录错误，可用离线路径完成同规格烘焙并如实标明路径。
- `views` 重开成品，生成 front、back、right、oblique 四张原生视图，检查每张有前景。视图名为模型坐标方向，工具不推测道具的正反。Codex 打开成图，用实际图像判断轮廓、空缺、厚度和颜色。游戏导出与游戏内使用另按目标引擎验证。
