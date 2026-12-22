# 개발용 Firebase 프로젝트의 비공개 Cloud Run 서비스에 소스를 배포합니다.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z][a-z0-9-]{4,28}[a-z0-9]$')]
    [string]$ProjectId,

    [ValidatePattern('^[a-z]+(-[a-z]+)+[0-9]+$')]
    [string]$Region = 'asia-northeast3'
)

$ErrorActionPreference = 'Stop'

# 기존 모바일 앱의 운영 프로젝트는 개발 배포 대상에서 제외합니다.
# Firebase 프로젝트와 Cloud Run 프로젝트를 같은 ID로 고정합니다.
if ($ProjectId -eq 'jireummak' -or $ProjectId -like 'demo-*') {
    throw '별도의 개발용 Firebase 프로젝트 ID를 입력하세요.'
}

$service = 'jireummak-ai-dev'
$serviceAccount = "$service@$ProjectId.iam.gserviceaccount.com"
$source = Split-Path -Parent $PSScriptRoot
$deployment = @(
    'run', 'deploy', $service,
    "--source=$source",
    "--project=$ProjectId",
    "--region=$Region",
    "--service-account=$serviceAccount",
    '--invoker-iam-check',
    '--no-allow-unauthenticated',
    '--min=0',
    '--max=2',
    '--timeout=30s',
    "--update-env-vars=APP_ENV=dev,FIREBASE_PROJECT_ID=$ProjectId"
)

if ($PSCmdlet.ShouldProcess("$ProjectId / $Region / $service", 'Cloud Run 소스 배포')) {
    if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) {
        throw 'Google Cloud CLI를 설치하고 gcloud auth login을 실행하세요.'
    }
    & gcloud @deployment
    if ($LASTEXITCODE -ne 0) {
        throw "Cloud Run 배포에 실패했습니다. gcloud 종료 코드 $LASTEXITCODE"
    }
}
