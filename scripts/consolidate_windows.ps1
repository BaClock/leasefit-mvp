param(
    [Parameter(Mandatory=$true)][string]$BackupDirectory,
    [string]$Image='leasefit-unify:latest',
    [string]$SourceIdentity='showcase-2026-11-30',
    [int]$Agency=1,
    [int]$ManagerUser=1
)
$ErrorActionPreference='Stop'
$ProjectDirectory=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$BackupDirectory=(Resolve-Path -LiteralPath $BackupDirectory).Path
$main=@('compose','-p','leasefit-mvp','-f','compose.yaml')
$showcase=@('compose','--env-file','.env.showcase','-p','leasefit-showcase','-f','compose.showcase.yaml','--profile','archive')
function Docker-Checked([string[]]$DockerArguments) {
    & docker @DockerArguments
    if($LASTEXITCODE -ne 0){throw ('Docker operation failed: '+$DockerArguments[0])}
}
Push-Location -LiteralPath $ProjectDirectory
$completed=$false
$schemaReady=$false
$servicesStopped=$false
try {
    if(Test-Path -LiteralPath (Join-Path $BackupDirectory 'completed.json')){
        $completed=$true
        Write-Output 'This cutover already completed. Use consolidate_showcase with the saved final export to verify idempotency.'
        exit 0
    }
    if(Test-Path -LiteralPath (Join-Path $BackupDirectory 'final-main.dump')){throw 'An unfinished cutover bundle already exists. Preserve it and resume using its saved export and reports; do not overwrite it.'}
    Docker-Checked @('image','inspect',$Image,'--format','{{.Id}}')
    Docker-Checked @('tag','leasefit-mvp-web:latest','leasefit-mvp-before-unify:20261130')
    Docker-Checked @('tag','leasefit-showcase-web:latest','leasefit-showcase-before-unify:20261130')
    $servicesStopped=$true
    Docker-Checked ($main+@('stop','web','listing-refresh'))
    Docker-Checked ($showcase+@('stop','web','listing-refresh'))
    foreach($file in @('.env','.env.showcase','compose.yaml','compose.showcase.yaml')) {
        Copy-Item -LiteralPath $file -Destination (Join-Path $BackupDirectory ('final-'+$file))
    }
    foreach($site in @(@('leasefit-mvp-db-1','final-main.dump'),@('leasefit-showcase-db-1','final-showcase.dump'))){
        Docker-Checked @('exec',$site[0],'sh','-ec','pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/leasefit-unify-final.dump')
        Docker-Checked @('cp',($site[0]+':/tmp/leasefit-unify-final.dump'),(Join-Path $BackupDirectory $site[1]))
    }
    $mount="$($BackupDirectory):/work"
    Docker-Checked @('run','--rm','-v','leasefit-metrapi-state:/state:ro','-v',$mount,$Image,'python','-c','import tarfile; t=tarfile.open("/work/final-metrapi-state.tar.gz","w:gz"); t.add("/state",arcname="metrapi-state"); t.close()')
    # Export the original schema with its original image, without applying new migrations to showcase.
    Docker-Checked @('run','--rm','--network','leasefit-showcase_default','--env-file','.env.showcase','-v',$mount,'-e','METRAPI_STATE_DIRECTORY=','leasefit-showcase-before-unify:20261130','sh','-ec','export SECRET_KEY=$LEASEFIT_DEMO_SECRET_KEY POSTGRES_PASSWORD=$LEASEFIT_DEMO_DB_PASSWORD POSTGRES_HOST=db POSTGRES_DB=leasefit_showcase POSTGRES_USER=leasefit_demo; python manage.py dumpdata auth.user leasefit --output /work/final-showcase.json')
    # Preserve the exact frozen MVP baseline for the post-transfer hash verification.
    Docker-Checked @('run','--rm','--network','leasefit-mvp_default','--env-file','.env','-v',$mount,'-v',"$($ProjectDirectory)/scripts/unification_fingerprints.py:/verify.py:ro",'-e','METRAPI_STATE_DIRECTORY=','-e','VERIFY_MODE=baseline','leasefit-mvp-before-unify:20261130','python','manage.py','shell','-c','exec(open("/verify.py").read())')
    $base=@('run','--rm','--network','leasefit-mvp_default','--env-file','.env','-v',$mount,'-e','METRAPI_STATE_DIRECTORY=','-e',"VERIFY_SOURCE_SYSTEM=$SourceIdentity",$Image)
    Docker-Checked ($base+@('python','manage.py','migrate','--noinput'))
    $schemaReady=$true
    Docker-Checked @('tag',$Image,'leasefit-mvp-web:latest')
    Docker-Checked ($base+@('python','manage.py','consolidate_showcase','--input','/work/final-showcase.json','--source',$SourceIdentity,'--agency',[string]$Agency,'--report','/work/final-preview.json'))
    Docker-Checked ($base+@('python','manage.py','consolidate_showcase','--input','/work/final-showcase.json','--source',$SourceIdentity,'--agency',[string]$Agency,'--report','/work/final-apply.json','--apply'))
    Docker-Checked ($base+@('python','manage.py','consolidate_showcase','--input','/work/final-showcase.json','--source',$SourceIdentity,'--agency',[string]$Agency,'--report','/work/final-repeat.json','--apply'))
    Docker-Checked ($base+@('python','manage.py','provision_unified_team','--manager-user',[string]$ManagerUser,'--agency',[string]$Agency,'--credentials-file','/work/credentials.json'))
    Docker-Checked @('run','--rm','--network','leasefit-mvp_default','--env-file','.env','-v',$mount,'-v',"$($ProjectDirectory)/scripts/unification_fingerprints.py:/verify.py:ro",'-e','METRAPI_STATE_DIRECTORY=','-e','VERIFY_MODE=check',$Image,'python','manage.py','shell','-c','exec(open("/verify.py").read())')
    Docker-Checked ($base+@('python','manage.py','shell','-c','import os; os.environ["VERIFY_SOURCE_FILE"]="/work/final-showcase.json"; exec(open("scripts/verify_consolidation.py").read())'))
    Docker-Checked @('tag',$Image,'leasefit-mvp-web:latest')
    Docker-Checked ($main+@('up','-d','--no-build','--wait','--wait-timeout','120','web','listing-refresh'))
    $health=Invoke-WebRequest 'http://localhost:8000/healthz'
    if($health.StatusCode -ne 200){throw 'MVP health check failed'}
    Docker-Checked @('exec','leasefit-mvp-db-1','sh','-ec','pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/leasefit-unify-after.dump')
    Docker-Checked @('cp','leasefit-mvp-db-1:/tmp/leasefit-unify-after.dump',(Join-Path $BackupDirectory 'merged-after.dump'))
    Docker-Checked ($showcase+@('stop','db'))
    @{source=$SourceIdentity;completed_at=(Get-Date).ToUniversalTime().ToString('o');image=$Image}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $BackupDirectory 'completed.json')
    $completed=$true
    Write-Output 'Unified MVP is healthy. Showcase stopped; original databases, volumes and configs retained.'
} finally {
    if(-not $completed -and $servicesStopped){
        # Restore service availability on any failure; never restore a dump over new data.
        if($schemaReady){ & docker tag $Image leasefit-mvp-web:latest }
        & docker @main up -d --no-build web listing-refresh
        & docker @showcase up -d --no-build db web listing-refresh
    }
    Pop-Location
}
