param(
    [ValidateRange(1, 100000)][int]$Steps = 3,
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,50}$')][string]$RunName = 'smoke-001',
    [switch]$Resume,
    [switch]$EvaluateTrain
)
$ErrorActionPreference = 'Stop'
$trainingRoot = Split-Path -Parent $PSScriptRoot
$baselineWasRunning = $false
function Invoke-TrainingDocker {
    param([string[]]$Arguments)
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Docker failed with exit code $LASTEXITCODE" }
}
Push-Location -LiteralPath $trainingRoot
try {
    Invoke-TrainingDocker -Arguments @('compose','-f','compose.training.yaml','build','prepare')
    Invoke-TrainingDocker -Arguments @('compose','--env-file','.env.semantic','-f','compose.semantic.yaml','exec','-T','web',
        'python','manage.py','semantic_corpus','--export-train','/app/semantic-artifacts/sft-train-reviewed.jsonl')
    Invoke-TrainingDocker -Arguments @('compose','-f','compose.training.yaml','run','--rm','prepare','prepare',
        '--input','/workspace/semantic-artifacts/sft-train-reviewed.jsonl','--dataset','/runs/dataset')
    Invoke-TrainingDocker -Arguments @('compose','-f','compose.training.yaml','run','--rm','prepare','download')
    $baselineNames = & docker ps -a --filter 'name=^leasefit-semantic-model$' --format '{{.Names}}'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect Docker; stop without touching other services' }
    if ($baselineNames -contains 'leasefit-semantic-model') {
        $baselineState = & docker inspect --format '{{.State.Running}}' leasefit-semantic-model
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect isolated baseline model' }
        $baselineWasRunning = $baselineState -eq 'true'
    }
    if ($baselineWasRunning) { Invoke-TrainingDocker -Arguments @('stop','leasefit-semantic-model') }
    $trainingArguments = @('compose','-f','compose.training.yaml','run','--rm','--name',"leasefit-lora-$RunName",'train','train',
        '--dataset','/runs/dataset','--output',"/runs/$RunName",'--steps',"$Steps")
    if ($Resume) { $trainingArguments += '--resume' }
    Invoke-TrainingDocker -Arguments $trainingArguments
    if ($EvaluateTrain) {
        Invoke-TrainingDocker -Arguments @('compose','-f','compose.training.yaml','run','--rm','train','evaluate',
            '--dataset','/runs/dataset','--split','train','--output',"/runs/$RunName/baseline-train.json")
        Invoke-TrainingDocker -Arguments @('compose','-f','compose.training.yaml','run','--rm','train','evaluate',
            '--dataset','/runs/dataset','--split','train','--adapter',"/runs/$RunName/adapter",'--output',"/runs/$RunName/adapter-train.json")
    }
} finally {
    if ($baselineWasRunning) { & docker start leasefit-semantic-model }
    Pop-Location
}
