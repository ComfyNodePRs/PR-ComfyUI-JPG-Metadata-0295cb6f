# PNG → JPG Converter

将 ComfyUI 输出的 PNG（含 workflow 元数据）批量转换为 JPG，并保留元数据到 EXIF 中。支持 CLI 和 GUI 两种方式。

## 安装

```bash
pip install -r requirements.txt
```

## 使用

### GUI 模式

```bash
python png2jpg_gui.py
```

拖入 PNG 文件或文件夹 → 设置参数 → 点击开始转换。支持中/英文界面切换。

### CLI 模式

```bash
python png2jpg.py [目录]
python png2jpg.py --recursive --quality 90 "D:/ComfyUI/output"
python png2jpg.py --dry-run --recursive "D:/ComfyUI/output"
```

## CLI 选项

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `input_dir` | 见脚本内 `DEFAULT_INPUT_DIR` | 输入目录 |
| `-q, --quality` | 95 | JPEG 质量 1–100 |
| `-r, --recursive` | 否 | 递归扫描子目录 |
| `--delete-original` | 否 | 转换后删除原 PNG |
| `--dry-run` | 否 | 预览模式（不实际转换） |
| `-o, --output-log` | 自动生成 | 日志文件路径 |

## 功能

- 读取 PNG tEXt 中的 `prompt` / `workflow` 元数据
- 写入 JPG EXIF UserComment (0x9286)
- 元数据超过 64KB 自动导出为同名的 `.json` 侧边文件
- GUI 支持拖拽、质量调节、大小过滤、元数据过滤、并行转换
- GUI 日志同时输出到 `logs/` 目录
