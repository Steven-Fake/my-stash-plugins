# Gallery Parser

将整个 `GalleryParser` 目录放入 Stash 插件目录后重新加载插件。Stash 使用的 Python 环境需要安装 `stashapi`（PyPI 包名 `stashapp-tools`）。插件通过 Stash 传入的 `server_connection` 连接服务器。

## 任务

**Parse gallery metadata**：解析并保存无标题图集的元信息。

只处理文件夹名称以 `c=`、`t=`、`p=`、`s=`、`ph=`、`d=` 或 `n=` 开头的图集；已有非空标题的图集跳过。保持原脚本的文件夹来源范围，不解析压缩包文件名。

**Add JVID gallery URLs** 筛选标题包含 `s=JVID`、不包含 `n=Archive`，且所有链接均不含 `https://www.jvid.com` 的图集。用现有 `code` 生成 `https://www.jvid.com/v/{code}` 并追加到 `urls`，保留已有链接。编号为空或只有空白的图集会跳过。

**整理 Cosplay 标签** 遍历 `(Category) ACGN` 下各分类的标签。以 `游戏 → 原神 → 雷电将军` 为例，排序名为 `游戏 原神 雷电将军`，并合并 `原神 雷电将军` 和 `游戏 原神 雷电将军` 两个别名。

## 文件夹格式

使用 URL 查询参数格式，例如：

```text
t=Summer&p=Alice&p=Bob&s=Studio&d=2024-02-29&n=Set001&ph=Camera+One
```

| 参数 | 元信息 | 规则 |
| --- | --- | --- |
| `c` | 分类标签 | 默认 `写真`，可选 `Cosplay`、`杂图` |
| `t` | 标题 | 全部实体成功解析后才写入 |
| `p` | 人物 | 可重复；按完整名称或别名匹配已有记录 |
| `s` | 工作室 | 按名称或别名匹配已有记录 |
| `ph` | 摄影师 | 可重复，使用 ` / ` 拼接 |
| `d` | 日期 | `YYYY`、`YYYY-MM` 或 `YYYY-MM-DD` |
| `n` | 编号 | 原样写入 |

使用 URL 编码表示参数中的特殊字符：空格可用 `+` 或 `%20`，字面 `+`、`&`、`=` 分别使用 `%2B`、`%26`、`%3D`。人物名称不按空格或逗号拆分。分类、人物和工作室必须事先存在，插件不会创建实体。名称和别名匹配不区分大小写；多条记录命中时视为歧义，不任取第一条。

标题还会按完整词或短语匹配已有标签名与别名，同一位置优先匹配较长名称；分类只由 `c` 决定。普通标题文字不要求全部对应标签。

## 部分解析

人物、工作室、分类标签查找失败或存在歧义时，记录警告，继续保存其他可解析字段。标题推断标签存在歧义时也继续保存其他字段。只要存在上述未解析项，更新请求就**不包含 `title`**，图集保留空标题，方便在 Stash 中筛选。补齐实体或修复别名后再次运行即可继续解析，成功后补上标题。

例如 `t=Summer&p=Alice&p=Unknown&s=Studio` 中只有 `Unknown` 未找到时，仍保存 Alice、Studio 和可匹配的标签，不写入标题。未知字段、无效日期、错误转义、重复单值字段或空参数属于格式错误，整条跳过并记录错误。

缺省字段不清空；人物和标签与已有关系合并去重。实际写入前重读图集，跳过已设置标题、已删除或目录发生变化的图集。更新失败不会自动重试，其他图集继续处理。

## Python 方法

[`GraphQLUtils.parse_galleries_metadata`](graphql.py) 是任务入口，返回计数统计。可选参数：`title_tags=True`、`title_tag_mode="words"`；`title_tag_mode="substring"` 允许中文子串匹配。

[`metadata.build_update`](metadata.py) 返回 `(payload, before, warnings)`，可独立用于构建更新请求，不访问服务器。存在未解析项时 `payload` 不含 `title`。

统计中的 `incomplete` 表示存在实体未解析，可与 `updated` 或 `unchanged` 同时计数。`error` 表示解析或读取失败，`update_error` 表示已尝试更新但未确认成功；发生这两类错误时任务返回非零退出码。
