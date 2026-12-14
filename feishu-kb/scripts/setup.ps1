# 安装固定版本的本地推理依赖，不向模型服务上传笔记。
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'feishu-kb'
$packages = Join-Path $root 'packages'
New-Item -ItemType Directory -Path $root -Force | Out-Null
$base = 'https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781'
$files = @{
    'onnx/model_quantized.onnx' = '15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc'
    'tokenizer.json' = '48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26'
}
foreach ($name in $files.Keys) {
    $dest = Join-Path $root (Split-Path $name -Leaf)
    if ((Test-Path -LiteralPath $dest) -and (Get-FileHash -LiteralPath $dest).Hash -eq $files[$name]) { continue }
    Invoke-WebRequest -Uri "$base/$name" -OutFile "$dest.part" -TimeoutSec 180
    if ((Get-FileHash -LiteralPath "$dest.part").Hash -ne $files[$name]) { throw "$name 校验失败" }
    Move-Item -LiteralPath "$dest.part" -Destination $dest -Force
}
$env:PYTHONPATH = $packages
python -B -c "import numpy, onnxruntime, tokenizers; assert tokenizers.__version__=='0.21.4'" 2>$null
if ($LASTEXITCODE -ne 0) {
    python -m pip install --only-binary=:all: --target $packages --upgrade 'numpy>=1.26,<3' 'onnxruntime>=1.18,<2' 'tokenizers==0.21.4'
    if ($LASTEXITCODE -ne 0) { throw '本机 Python 依赖安装失败' }
}
python -B -X utf8 "$PSScriptRoot\kb.py" check
if ($LASTEXITCODE -ne 0) { throw '中文模型检查失败' }
