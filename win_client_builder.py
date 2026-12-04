"""
Builds the zero-install Windows Sync Client & Desktop GUI package (`dist_client/` and ZIP).
Strictly enforces UTF-8 BOM on Windows PowerShell/CSV/TXT files and ZipInfo UTF-8 flag (0x800)
so Chinese characters never garble on Windows 7/10/11.
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from typing import Dict

from quote_engine import (
    DEFAULT_TEMPLATE_PATH,
    generate_batch_template_csv_utf8_bom,
    generate_batch_template_xlsx_bytes,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "dist_client")

BAT_LAUNCHER_SYNC = (
    "@echo off\r\n"
    "setlocal\r\n"
    "chcp 65001 >nul\r\n"
    "powershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0win_sync_agent.ps1\"\r\n"
    "if errorlevel 1 pause\r\n"
)

BAT_LAUNCHER_GUI = (
    "@echo off\r\n"
    "setlocal\r\n"
    "chcp 65001 >nul\r\n"
    "powershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0win_client_ui.ps1\"\r\n"
    "if errorlevel 1 pause\r\n"
)

PS1_SYNC_AGENT = r'''[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Net.Http

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath = Join-Path $BaseDir "config.json"
$WatchDir = Join-Path $BaseDir "待上传报价表"
$ArchiveDir = Join-Path $BaseDir "已上传备份"
$ResultDir = Join-Path $BaseDir "已完成结果"
$StatePath = Join-Path $BaseDir "sync_state.json"

New-Item -ItemType Directory -Force -Path $WatchDir, $ArchiveDir, $ResultDir | Out-Null

$ServerUrl = "http://127.0.0.1:8888"
$ClientName = $env:COMPUTERNAME
if (Test-Path $ConfigPath) {
    try {
        $cfg = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.server_url) { $ServerUrl = $cfg.server_url.TrimEnd("/") }
        if ($cfg.client_name) { $ClientName = $cfg.client_name }
    } catch {}
}

$LastSeq = 0
if (Test-Path $StatePath) {
    try {
        $st = Get-Content -Path $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($st.last_seq) { $LastSeq = [int]$st.last_seq }
    } catch {}
}

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  1688 采集报价自动同步助手 (Windows -> Mac -> AK链接回传)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "Mac 中央地址: $ServerUrl"
Write-Host "自动上传目录: $WatchDir"
Write-Host "结果回传目录: $ResultDir"
Write-Host ""

# 尝试使用 Edge/Chrome 应用窗口模式打开工作台，无边框更像桌面软件
$OpenedApp = $false
$EdgePaths = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
)
foreach ($exe in $EdgePaths) {
    if ($exe -and (Test-Path $exe)) {
        try {
            Start-Process -FilePath $exe -ArgumentList "--app=$ServerUrl"
            $OpenedApp = $true
            break
        } catch {}
    }
}
if (-not $OpenedApp) {
    try { Start-Process $ServerUrl } catch {}
}

$Http = New-Object System.Net.Http.HttpClient
$Http.Timeout = [TimeSpan]::FromSeconds(15)
$Utf8Bom = New-Object System.Text.UTF8Encoding($true)
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Get-Utf8String([string]$Url) {
    $resp = $Http.GetAsync($Url).GetAwaiter().GetResult()
    $bytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    if (-not $resp.IsSuccessStatusCode) {
        throw "HTTP $([int]$resp.StatusCode): $text"
    }
    return $text
}

function Post-JsonUtf8([string]$Url, [object]$Obj) {
    $json = $Obj | ConvertTo-Json -Depth 8 -Compress
    $content = New-Object System.Net.Http.StringContent($json, [System.Text.Encoding]::UTF8, "application/json")
    $resp = $Http.PostAsync($Url, $content).GetAwaiter().GetResult()
    $bytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    if (-not $resp.IsSuccessStatusCode) {
        throw "HTTP $([int]$resp.StatusCode): $text"
    }
    return $text | ConvertFrom-Json
}

function Find-SidecarUrl([string]$FilePath) {
    $candidates = @(
        "$FilePath.url.txt",
        ([System.IO.Path]::ChangeExtension($FilePath, ".url.txt")),
        ([System.IO.Path]::ChangeExtension($FilePath, ".txt"))
    )
    foreach ($cand in $candidates) {
        if ($cand -and (Test-Path $cand)) {
            $raw = [System.IO.File]::ReadAllText($cand, [System.Text.Encoding]::UTF8)
            $trimmed = if ($null -ne $raw) { $raw.Trim() } else { "" }
            if ($trimmed -and ($trimmed -match 'https?://[^\s<>"\u4e00-\u9fff]+')) {
                $trimmed = $Matches[0].TrimEnd(',', ';')
            }
            return @{ path = $cand; url = $trimmed; stamp = (Get-Item $cand).LastWriteTimeUtc.Ticks }
        }
    }
    return @{ path = ""; url = ""; stamp = 0 }
}

function Upload-QuoteFile([string]$FilePath, [hashtable]$SidecarInfo) {
    $fileName = [System.IO.Path]::GetFileName($FilePath)
    $ext = [System.IO.Path]::GetExtension($FilePath)
    if (-not $ext) { $ext = ".xlsx" }
    $sidecarUrl = $SidecarInfo.url

    $multipart = New-Object System.Net.Http.MultipartFormDataContent
    $fileBytes = [System.IO.File]::ReadAllBytes($FilePath)
    $byteContent = New-Object System.Net.Http.ByteArrayContent($fileBytes)
    $multipart.Add($byteContent, "file", "upload$ext")
    $multipart.Add((New-Object System.Net.Http.StringContent($fileName, [System.Text.Encoding]::UTF8)), "original_filename")
    if ($sidecarUrl) {
        $urlContent = New-Object System.Net.Http.StringContent($sidecarUrl, [System.Text.Encoding]::UTF8)
        $multipart.Add($urlContent, "fallback_url")
    }

    $resp = $Http.PostAsync("$ServerUrl/api/quote/parse-file", $multipart).GetAwaiter().GetResult()
    $respBytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
    $respText = [System.Text.Encoding]::UTF8.GetString($respBytes)
    if (-not $resp.IsSuccessStatusCode) {
        throw $respText
    }
    $parsed = $respText | ConvertFrom-Json
    $parsedItems = @()
    if ($null -ne $parsed -and $null -ne $parsed.items) {
        $parsedItems = @($parsed.items | Where-Object { $null -ne $_ })
    }
    $validItems = @()
    foreach ($it in $parsedItems) {
        if ($it.url -and $it.url.StartsWith("http")) {
            $validItems += @{
                url = $it.url
                cost_cny = $it.cost_cny
                weight_value = $it.weight_g
                weight_unit = "g"
                margin_pct = $it.margin_pct
                exchange_rate = $it.exchange_rate
                country = $it.country
                preference = $it.preference
                quote_usd = $it.quote_usd
                freight_cny = $it.freight_cny
                profit_cny = $it.profit_cny
                channel = $it.channel
                logistics_attr = $it.logistics_attr
                quote_source = $it.quote_source
                shipping_template = $it.shipping_template
                category = $it.category
                note = $it.note
            }
        }
    }
    if ($validItems.Count -eq 0) {
        throw "文件 [$fileName] 缺少采集地址（若使用原版《新报价表》，请同时放入同名的 .url.txt 或在网页端上传）"
    }
    $batchRes = Post-JsonUtf8 "$ServerUrl/api/tasks/batch" @{
        client_name = $ClientName
        items = $validItems
    }
    return $batchRes
}

$FailedFiles = @{}
Write-Host "[*] 自动同步循环已启动（每 3 秒检查上传与 AK 结果回传，按 Ctrl+C 停止）" -ForegroundColor Green

while ($true) {
    try {
        # 1. 扫描待上传报价表目录
        $files = Get-ChildItem -Path $WatchDir -File | Where-Object {
            ($_.Extension -in ".xlsm", ".xlsx", ".csv") -and (-not $_.Name.StartsWith("~$"))
        }
        foreach ($f in $files) {
            $sidecar = Find-SidecarUrl $f.FullName
            $sig = "$($f.LastWriteTimeUtc.Ticks)|$($sidecar.stamp)"
            if ($FailedFiles[$f.FullName] -eq $sig) {
                continue
            }
            Write-Host "[↑] 发现新报价表 [$($f.Name)]，正在同步上传到 Mac..." -ForegroundColor Yellow
            try {
                $res = Upload-QuoteFile $f.FullName $sidecar
                $createdList = @()
                if ($null -ne $res -and $null -ne $res.created) {
                    $createdList = @($res.created | Where-Object { $null -ne $_ })
                }
                $cnt = $createdList.Count
                Write-Host "[+] 上传并排入 Mac 采集队列成功 ($cnt 条)" -ForegroundColor Green
                $FailedFiles.Remove($f.FullName)
                $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
                Move-Item -Path $f.FullName -Destination (Join-Path $ArchiveDir "${stamp}_$($f.Name)") -Force
                if ($sidecar.path -and (Test-Path $sidecar.path)) {
                    $sideName = [System.IO.Path]::GetFileName($sidecar.path)
                    Move-Item -Path $sidecar.path -Destination (Join-Path $ArchiveDir "${stamp}_$sideName") -Force
                }
            } catch {
                $FailedFiles[$f.FullName] = $sig
                Write-Host "[!] 处理 [$($f.Name)] 失败（修改文件或补齐 .url.txt 后将自动重试）: $($_.Exception.Message)" -ForegroundColor Red
            }
        }

        # 2. 拉取 Mac 新完成的 AK 链接任务
        $syncRaw = Get-Utf8String "$ServerUrl/api/sync/completed?since_seq=$LastSeq"
        $syncData = $syncRaw | ConvertFrom-Json
        $newTasks = @()
        if ($null -ne $syncData -and $null -ne $syncData.tasks) {
            $newTasks = @($syncData.tasks | Where-Object { $null -ne $_ -and $_.task_id })
        }
        if ($newTasks.Count -gt 0) {
            foreach ($t in $newTasks) {
                $akUrl = if ($t.ak_frontend_url) { $t.ak_frontend_url } else { $t.ak_direct_url }
                Write-Host "[↓] 同步完成结果 [$($t.task_id)] SKU=$($t.main_sku) 报价=`$$($t.quote_usd) -> AK: $akUrl" -ForegroundColor Green

                # 下载填充好的报价单 .xlsx
                try {
                    $qResp = $Http.GetAsync("$ServerUrl/api/tasks/$($t.task_id)/quote.xlsx").GetAwaiter().GetResult()
                    if ($qResp.IsSuccessStatusCode) {
                        $qBytes = $qResp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
                        [System.IO.File]::WriteAllBytes((Join-Path $ResultDir "报价单_$($t.task_id).xlsx"), $qBytes)
                    }
                } catch {}

                # 写入易读 UTF-8 BOM TXT 日志（仅首次新建写 BOM，追加使用无 BOM UTF-8）
                $line = "[$($t.updated_at)] $($t.task_id) | SKU: $($t.main_sku) | 报价: `$$($t.quote_usd) | 渠道: $($t.channel) | AK链接: $akUrl | 来源: $($t.url)`r`n"
                $txtPath = Join-Path $ResultDir "AK链接汇总.txt"
                if (-not (Test-Path $txtPath) -or ((Get-Item $txtPath).Length -eq 0)) {
                    [System.IO.File]::WriteAllText($txtPath, $line, $Utf8Bom)
                } else {
                    [System.IO.File]::AppendAllText($txtPath, $line, $Utf8NoBom)
                }

                if ([int]$t.completed_seq -gt $LastSeq) {
                    $LastSeq = [int]$t.completed_seq
                }
            }

            # 下载最新全量 UTF-8 BOM CSV（Windows Excel 双击不乱码）
            try {
                $csvResp = $Http.GetAsync("$ServerUrl/api/export/results.csv").GetAwaiter().GetResult()
                if ($csvResp.IsSuccessStatusCode) {
                    $csvBytes = $csvResp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
                    [System.IO.File]::WriteAllBytes((Join-Path $ResultDir "AK链接汇总.csv"), $csvBytes)
                }
            } catch {}

            @{ last_seq = $LastSeq } | ConvertTo-Json | ForEach-Object {
                [System.IO.File]::WriteAllText($StatePath, $_, $Utf8Bom)
            }
        }
    } catch {
        # 静默等待重连
    }
    Start-Sleep -Seconds 3
}
'''

PS1_WIN_UI = r'''[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Net.Http

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath = Join-Path $BaseDir "config.json"
$ResultDir = Join-Path $BaseDir "已完成结果"
$StatePath = Join-Path $BaseDir "sync_state.json"
New-Item -ItemType Directory -Force -Path $ResultDir | Out-Null

$DefaultServer = "http://127.0.0.1:8888"
if (Test-Path $ConfigPath) {
    try {
        $cfg = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.server_url) { $DefaultServer = $cfg.server_url.TrimEnd("/") }
    } catch {}
}

$script:LastSeq = 0
if (Test-Path $StatePath) {
    try {
        $st = Get-Content -Path $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($st.last_seq) { $script:LastSeq = [int]$st.last_seq }
    } catch {}
}

$Http = New-Object System.Net.Http.HttpClient
$Http.Timeout = [TimeSpan]::FromSeconds(10)
$Utf8Bom = New-Object System.Text.UTF8Encoding($true)

function Parse-DoubleSafe([string]$Raw, [string]$FieldName) {
    $val = 0.0
    if (-not [double]::TryParse($Raw.Trim(), [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
        throw "[$FieldName] 必须是合法数字"
    }
    return $val
}

function Invoke-ApiPostJson([string]$Url, [object]$BodyObj) {
    $json = $BodyObj | ConvertTo-Json -Depth 8 -Compress
    $content = New-Object System.Net.Http.StringContent($json, [System.Text.Encoding]::UTF8, "application/json")
    $resp = $Http.PostAsync($Url, $content).GetAwaiter().GetResult()
    $bytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
    $txt = [System.Text.Encoding]::UTF8.GetString($bytes)
    if (-not $resp.IsSuccessStatusCode) { throw $txt }
    return $txt | ConvertFrom-Json
}

$form = New-Object System.Windows.Forms.Form
$form.Text = "采集报价与 AK 链接协同客户端 (Windows UTF-8 桌面版)"
$form.Size = New-Object System.Drawing.Size(980, 740)
$form.StartPosition = "CenterScreen"
$form.BackColor = [System.Drawing.Color]::FromArgb(245, 247, 250)
$form.Font = New-Object System.Drawing.Font("Microsoft YaHei UI", 9)

$top = New-Object System.Windows.Forms.Panel
$top.Dock = "Top"
$top.Height = 64
$top.BackColor = [System.Drawing.Color]::FromArgb(29, 78, 216)
$form.Controls.Add($top)

$lblTitle = New-Object System.Windows.Forms.Label
$lblTitle.Text = "跨境采集与智能报价客户端 (Mac 中央节点)"
$lblTitle.Font = New-Object System.Drawing.Font("Microsoft YaHei UI", 13, [System.Drawing.FontStyle]::Bold)
$lblTitle.ForeColor = [System.Drawing.Color]::White
$lblTitle.Location = New-Object System.Drawing.Point(18, 10)
$lblTitle.AutoSize = $true
$top.Controls.Add($lblTitle)

$lblSub = New-Object System.Windows.Forms.Label
$lblSub.Text = "上传 1688/其他采集地址(支持多行) + 成本克重自动算价/直接报价 -> Mac 采集刊登 -> 自动同步 AK 链接到本地"
$lblSub.ForeColor = [System.Drawing.Color]::FromArgb(219, 234, 254)
$lblSub.Location = New-Object System.Drawing.Point(18, 38)
$lblSub.AutoSize = $true
$top.Controls.Add($lblSub)

$card = New-Object System.Windows.Forms.Panel
$card.Location = New-Object System.Drawing.Point(16, 76)
$card.Size = New-Object System.Drawing.Size(932, 266)
$card.BackColor = [System.Drawing.Color]::White
$card.BorderStyle = "FixedSingle"
$form.Controls.Add($card)

# Row 1: Server + Client
$lSrv = New-Object System.Windows.Forms.Label; $lSrv.Text = "Mac 地址:"; $lSrv.Location = New-Object System.Drawing.Point(14, 15); $lSrv.AutoSize = $true; $card.Controls.Add($lSrv)
$tSrv = New-Object System.Windows.Forms.TextBox; $tSrv.Text = $DefaultServer; $tSrv.Location = New-Object System.Drawing.Point(95, 12); $tSrv.Size = New-Object System.Drawing.Size(260, 24); $card.Controls.Add($tSrv)
$lUser = New-Object System.Windows.Forms.Label; $lUser.Text = "终端标识:"; $lUser.Location = New-Object System.Drawing.Point(375, 15); $lUser.AutoSize = $true; $card.Controls.Add($lUser)
$tUser = New-Object System.Windows.Forms.TextBox; $tUser.Text = $env:COMPUTERNAME; $tUser.Location = New-Object System.Drawing.Point(455, 12); $tUser.Size = New-Object System.Drawing.Size(190, 24); $card.Controls.Add($tUser)

$btnWeb = New-Object System.Windows.Forms.Button
$btnWeb.Text = "打开网页完整版"
$btnWeb.Location = New-Object System.Drawing.Point(665, 10)
$btnWeb.Size = New-Object System.Drawing.Size(124, 28)
$btnWeb.Add_Click({ Start-Process $tSrv.Text.Trim() })
$card.Controls.Add($btnWeb)

$btnOpenDir = New-Object System.Windows.Forms.Button
$btnOpenDir.Text = "打开结果文件夹"
$btnOpenDir.Location = New-Object System.Drawing.Point(796, 10)
$btnOpenDir.Size = New-Object System.Drawing.Size(122, 28)
$btnOpenDir.Add_Click({ Start-Process explorer.exe $ResultDir })
$card.Controls.Add($btnOpenDir)

# Row 2: URLs (multiline)
$lUrl = New-Object System.Windows.Forms.Label; $lUrl.Text = "采集地址:"; $lUrl.Location = New-Object System.Drawing.Point(14, 52); $lUrl.AutoSize = $true; $card.Controls.Add($lUrl)
$tUrl = New-Object System.Windows.Forms.TextBox
$tUrl.Location = New-Object System.Drawing.Point(95, 47)
$tUrl.Size = New-Object System.Drawing.Size(822, 44)
$tUrl.Multiline = $true
$tUrl.ScrollBars = "Vertical"
$tUrl.AcceptsReturn = $true
$card.Controls.Add($tUrl)

# Row 3: Quote params
$lCost = New-Object System.Windows.Forms.Label; $lCost.Text = "成本(CNY):"; $lCost.Location = New-Object System.Drawing.Point(14, 106); $lCost.AutoSize = $true; $card.Controls.Add($lCost)
$tCost = New-Object System.Windows.Forms.TextBox; $tCost.Text = "65"; $tCost.Location = New-Object System.Drawing.Point(95, 103); $tCost.Size = New-Object System.Drawing.Size(68, 24); $card.Controls.Add($tCost)

$lWeight = New-Object System.Windows.Forms.Label; $lWeight.Text = "重量:"; $lWeight.Location = New-Object System.Drawing.Point(174, 106); $lWeight.AutoSize = $true; $card.Controls.Add($lWeight)
$tWeight = New-Object System.Windows.Forms.TextBox; $tWeight.Text = "680"; $tWeight.Location = New-Object System.Drawing.Point(214, 103); $tWeight.Size = New-Object System.Drawing.Size(64, 24); $card.Controls.Add($tWeight)
$cUnit = New-Object System.Windows.Forms.ComboBox; $cUnit.DropDownStyle = "DropDownList"; [void]$cUnit.Items.AddRange(@("g", "kg")); $cUnit.SelectedIndex = 0; $cUnit.Location = New-Object System.Drawing.Point(282, 103); $cUnit.Size = New-Object System.Drawing.Size(48, 24); $card.Controls.Add($cUnit)

$lMargin = New-Object System.Windows.Forms.Label; $lMargin.Text = "利润率(%):"; $lMargin.Location = New-Object System.Drawing.Point(342, 106); $lMargin.AutoSize = $true; $card.Controls.Add($lMargin)
$tMargin = New-Object System.Windows.Forms.TextBox; $tMargin.Text = "20"; $tMargin.Location = New-Object System.Drawing.Point(420, 103); $tMargin.Size = New-Object System.Drawing.Size(52, 24); $card.Controls.Add($tMargin)

$lRate = New-Object System.Windows.Forms.Label; $lRate.Text = "汇率:"; $lRate.Location = New-Object System.Drawing.Point(482, 106); $lRate.AutoSize = $true; $card.Controls.Add($lRate)
$tRate = New-Object System.Windows.Forms.TextBox; $tRate.Text = "6.66"; $tRate.Location = New-Object System.Drawing.Point(524, 103); $tRate.Size = New-Object System.Drawing.Size(54, 24); $card.Controls.Add($tRate)

$lDirect = New-Object System.Windows.Forms.Label; $lDirect.Text = "或直接报价($):"; $lDirect.Location = New-Object System.Drawing.Point(590, 106); $lDirect.AutoSize = $true; $card.Controls.Add($lDirect)
$tDirect = New-Object System.Windows.Forms.TextBox; $tDirect.Location = New-Object System.Drawing.Point(690, 103); $tDirect.Size = New-Object System.Drawing.Size(86, 24); $card.Controls.Add($tDirect)

$btnCalc = New-Object System.Windows.Forms.Button
$btnCalc.Text = "算价预览"
$btnCalc.Location = New-Object System.Drawing.Point(792, 101)
$btnCalc.Size = New-Object System.Drawing.Size(124, 28)
$card.Controls.Add($btnCalc)

# Preview Label
$lblPreview = New-Object System.Windows.Forms.Label
$lblPreview.Text = "报价预览: 点击[算价预览]可按《新报价表20230504(3)》公式自动核算；留空[直接报价]则提交时自动算价。"
$lblPreview.ForeColor = [System.Drawing.Color]::FromArgb(29, 78, 216)
$lblPreview.Location = New-Object System.Drawing.Point(14, 140)
$lblPreview.Size = New-Object System.Drawing.Size(900, 28)
$card.Controls.Add($lblPreview)

# Category, Shipping, Preference
$lCat = New-Object System.Windows.Forms.Label; $lCat.Text = "AK 分类:"; $lCat.Location = New-Object System.Drawing.Point(14, 178); $lCat.AutoSize = $true; $card.Controls.Add($lCat)
$tCat = New-Object System.Windows.Forms.ComboBox
$tCat.DropDownStyle = "DropDown"
[void]$tCat.Items.AddRange(@("自动判断", "阅读镜(Reading Glasses)", "太阳镜(Sunglasses)", "戒指(Rings)", "厨房收纳用品(Kitchen Storage & Organization)", "收纳篮(Storage Baskets)", "手机包/手机壳(Mobile Phone Cases & Covers)", "项链(Necklace)", "耳饰(Earrings)", "桌面装饰灯(Table Lamps)"))
$tCat.Text = "自动判断"
$tCat.Location = New-Object System.Drawing.Point(95, 175)
$tCat.Size = New-Object System.Drawing.Size(210, 24)
$card.Controls.Add($tCat)

$lShip = New-Object System.Windows.Forms.Label; $lShip.Text = "运费模板:"; $lShip.Location = New-Object System.Drawing.Point(320, 178); $lShip.AutoSize = $true; $card.Controls.Add($lShip)
$tShip = New-Object System.Windows.Forms.ComboBox
$tShip.DropDownStyle = "DropDown"
[void]$tShip.Items.AddRange(@("普货 包邮", "菜鸟特货包邮", "带电包邮模板", "巴西仿牌-包邮", "普货 运费自动计算", "特货 运费自动计算", "电池 运费自动计算"))
$tShip.Text = "普货 包邮"
$tShip.Location = New-Object System.Drawing.Point(392, 175)
$tShip.Size = New-Object System.Drawing.Size(170, 24)
$card.Controls.Add($tShip)

$lPref = New-Object System.Windows.Forms.Label; $lPref.Text = "报价渠道:"; $lPref.Location = New-Object System.Drawing.Point(578, 178); $lPref.AutoSize = $true; $card.Controls.Add($lPref)
$cPref = New-Object System.Windows.Forms.ComboBox
$cPref.DropDownStyle = "DropDownList"
[void]$cPref.Items.AddRange(@("Aliexpress 普货", "普货最低", "全场最低", "带电最低", "特货最低"))
$cPref.SelectedIndex = 0
$cPref.Location = New-Object System.Drawing.Point(650, 175)
$cPref.Size = New-Object System.Drawing.Size(150, 24)
$card.Controls.Add($cPref)

# Action Buttons
$btnSubmit = New-Object System.Windows.Forms.Button
$btnSubmit.Text = "同步到 Mac 并开始采集上架"
$btnSubmit.Location = New-Object System.Drawing.Point(14, 216)
$btnSubmit.Size = New-Object System.Drawing.Size(230, 36)
$btnSubmit.BackColor = [System.Drawing.Color]::FromArgb(29, 78, 216)
$btnSubmit.ForeColor = [System.Drawing.Color]::White
$btnSubmit.FlatStyle = "Flat"
$card.Controls.Add($btnSubmit)

$btnUpload = New-Object System.Windows.Forms.Button
$btnUpload.Text = "上传报价表(.xlsm/.xlsx/.csv)"
$btnUpload.Location = New-Object System.Drawing.Point(258, 216)
$btnUpload.Size = New-Object System.Drawing.Size(230, 36)
$card.Controls.Add($btnUpload)

$btnRefresh = New-Object System.Windows.Forms.Button
$btnRefresh.Text = "立即刷新同步"
$btnRefresh.Location = New-Object System.Drawing.Point(502, 216)
$btnRefresh.Size = New-Object System.Drawing.Size(130, 36)
$card.Controls.Add($btnRefresh)

$lblSyncState = New-Object System.Windows.Forms.Label
$lblSyncState.Text = "自动同步状态: 初始化连接中..."
$lblSyncState.ForeColor = [System.Drawing.Color]::FromArgb(4, 120, 87)
$lblSyncState.Location = New-Object System.Drawing.Point(648, 224)
$lblSyncState.Size = New-Object System.Drawing.Size(270, 24)
$card.Controls.Add($lblSyncState)

# Grid
$grid = New-Object System.Windows.Forms.DataGridView
$grid.Location = New-Object System.Drawing.Point(16, 354)
$grid.Size = New-Object System.Drawing.Size(932, 330)
$grid.BackgroundColor = [System.Drawing.Color]::White
$grid.ReadOnly = $true
$grid.AllowUserToAddRows = $false
$grid.SelectionMode = "FullRowSelect"
$grid.AutoSizeColumnsMode = "Fill"
$grid.RowHeadersVisible = $false
$form.Controls.Add($grid)

[void]$grid.Columns.Add("id", "任务编号")
[void]$grid.Columns.Add("status", "状态")
[void]$grid.Columns.Add("quote", "报价($)")
[void]$grid.Columns.Add("channel", "渠道")
[void]$grid.Columns.Add("sku", "主SKU")
[void]$grid.Columns.Add("ak", "AK链接 (双击复制并打开)")
[void]$grid.Columns.Add("time", "更新时间")

$grid.Add_CellDoubleClick({
    param($sender, $e)
    if ($e.RowIndex -ge 0) {
        $ak = [string]$grid.Rows[$e.RowIndex].Cells["ak"].Value
        if ($ak -and $ak.StartsWith("http")) {
            [System.Windows.Forms.Clipboard]::SetText($ak)
            Start-Process $ak
            [System.Windows.Forms.MessageBox]::Show("已复制并打开 AK 链接:`n$ak", "AK 链接已同步", "OK", "Information")
        }
    }
})

$btnCalc.Add_Click({
    try {
        $sUrl = $tSrv.Text.Trim().TrimEnd("/")
        $res = Invoke-ApiPostJson "$sUrl/api/quote/calculate" @{
            cost_cny = (Parse-DoubleSafe $tCost.Text "成本")
            weight_value = (Parse-DoubleSafe $tWeight.Text "重量")
            weight_unit = [string]$cUnit.SelectedItem
            margin_pct = (Parse-DoubleSafe $tMargin.Text "利润率")
            exchange_rate = (Parse-DoubleSafe $tRate.Text "汇率")
            country = "巴西"
            preference = [string]$cPref.SelectedItem
        }
        $rec = $res.recommended
        $lblPreview.Text = "推荐报价: `$$($rec.quote_usd) | 线路: $($rec.channel) ($($rec.logistics_attr)) | 运费: ¥$($rec.freight_cny) | 预估利润: ¥$($rec.profit_cny)"
    } catch {
        [System.Windows.Forms.MessageBox]::Show("算价失败: $($_.Exception.Message)", "提示", "OK", "Warning")
    }
})

$btnSubmit.Add_Click({
    $urls = @($tUrl.Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
    if ($urls.Count -eq 0) {
        [System.Windows.Forms.MessageBox]::Show("请输入至少一条采集商品地址", "提示", "OK", "Warning")
        return
    }
    try {
        $sUrl = $tSrv.Text.Trim().TrimEnd("/")
        $catVal = if ([string]::IsNullOrWhiteSpace($tCat.Text)) { "自动判断" } else { $tCat.Text.Trim() }
        $shipVal = if ([string]::IsNullOrWhiteSpace($tShip.Text)) { "普货 包邮" } else { $tShip.Text.Trim() }
        $items = @()
        foreach ($u in $urls) {
            $item = @{
                url = $u
                shipping_template = $shipVal
                category = $catVal
            }
            if (-not [string]::IsNullOrWhiteSpace($tDirect.Text)) {
                $item["quote_usd"] = (Parse-DoubleSafe $tDirect.Text "直接报价")
            } else {
                $item["cost_cny"] = (Parse-DoubleSafe $tCost.Text "成本")
                $item["weight_value"] = (Parse-DoubleSafe $tWeight.Text "重量")
                $item["weight_unit"] = [string]$cUnit.SelectedItem
                $item["margin_pct"] = (Parse-DoubleSafe $tMargin.Text "利润率")
                $item["exchange_rate"] = (Parse-DoubleSafe $tRate.Text "汇率")
                $item["country"] = "巴西"
                $item["preference"] = [string]$cPref.SelectedItem
            }
            $items += $item
        }
        $res = Invoke-ApiPostJson "$sUrl/api/tasks/batch" @{
            client_name = $tUser.Text.Trim()
            items = $items
        }
        $tUrl.Text = ""
        $createdList = @()
        if ($null -ne $res -and $null -ne $res.created) {
            $createdList = @($res.created | Where-Object { $null -ne $_ })
        }
        $cnt = $createdList.Count
        if ($cnt -gt 0) {
            $first = $createdList[0]
            [System.Windows.Forms.MessageBox]::Show("已同步 $cnt 条任务到 Mac 队列！`n首个编号: $($first.task_id)`n核算报价: `$$($first.quote_usd)", "提交成功", "OK", "Information")
        } else {
            [System.Windows.Forms.MessageBox]::Show("已同步 $cnt 条任务到 Mac 队列！", "提交成功", "OK", "Information")
        }
        Start-BackgroundPoll
    } catch {
        [System.Windows.Forms.MessageBox]::Show("提交失败: $($_.Exception.Message)", "错误", "OK", "Error")
    }
})

$btnUpload.Add_Click({
    $dlg = New-Object System.Windows.Forms.OpenFileDialog
    $dlg.Filter = "报价表文件 (*.xlsm;*.xlsx;*.csv)|*.xlsm;*.xlsx;*.csv"
    if ($dlg.ShowDialog() -ne "OK") { return }
    try {
        $sUrl = $tSrv.Text.Trim().TrimEnd("/")
        $catVal = if ([string]::IsNullOrWhiteSpace($tCat.Text)) { "自动判断" } else { $tCat.Text.Trim() }
        $shipVal = if ([string]::IsNullOrWhiteSpace($tShip.Text)) { "普货 包邮" } else { $tShip.Text.Trim() }
        $fileName = [System.IO.Path]::GetFileName($dlg.FileName)
        $ext = [System.IO.Path]::GetExtension($dlg.FileName)
        if (-not $ext) { $ext = ".xlsx" }
        $multipart = New-Object System.Net.Http.MultipartFormDataContent
        $bytes = [System.IO.File]::ReadAllBytes($dlg.FileName)
        $bc = New-Object System.Net.Http.ByteArrayContent($bytes)
        $multipart.Add($bc, "file", "upload$ext")
        $multipart.Add((New-Object System.Net.Http.StringContent($fileName, [System.Text.Encoding]::UTF8)), "original_filename")
        $multipart.Add((New-Object System.Net.Http.StringContent([string]$cPref.SelectedItem, [System.Text.Encoding]::UTF8)), "preference")
        $multipart.Add((New-Object System.Net.Http.StringContent($shipVal, [System.Text.Encoding]::UTF8)), "shipping_template")
        $multipart.Add((New-Object System.Net.Http.StringContent($catVal, [System.Text.Encoding]::UTF8)), "category")
        $firstUrl = ($tUrl.Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 } | Select-Object -First 1)
        if ($firstUrl) {
            $multipart.Add((New-Object System.Net.Http.StringContent($firstUrl, [System.Text.Encoding]::UTF8)), "fallback_url")
        }
        $resp = $Http.PostAsync("$sUrl/api/quote/parse-file", $multipart).GetAwaiter().GetResult()
        $rBytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
        $rText = [System.Text.Encoding]::UTF8.GetString($rBytes)
        if (-not $resp.IsSuccessStatusCode) { throw $rText }
        $parsed = $rText | ConvertFrom-Json
        $parsedItems = @()
        if ($null -ne $parsed -and $null -ne $parsed.items) {
            $parsedItems = @($parsed.items | Where-Object { $null -ne $_ })
        }
        $valid = @()
        foreach ($it in $parsedItems) {
            if ($it.url -and $it.url.StartsWith("http")) {
                $valid += @{
                    url = $it.url
                    cost_cny = $it.cost_cny
                    weight_value = $it.weight_g
                    weight_unit = "g"
                    margin_pct = $it.margin_pct
                    exchange_rate = $it.exchange_rate
                    country = $it.country
                    preference = $it.preference
                    quote_usd = $it.quote_usd
                    freight_cny = $it.freight_cny
                    profit_cny = $it.profit_cny
                    channel = $it.channel
                    logistics_attr = $it.logistics_attr
                    quote_source = $it.quote_source
                    shipping_template = if ($it.shipping_template) { $it.shipping_template } else { $shipVal }
                    category = if ($it.category) { $it.category } else { $catVal }
                    note = $it.note
                }
            }
        }
        if ($valid.Count -eq 0) {
            [System.Windows.Forms.MessageBox]::Show("文件已解析，但缺少采集地址。请先在上方[采集地址]框粘贴链接后再上传原版报价表。", "需要采集地址", "OK", "Warning")
            return
        }
        $batch = Invoke-ApiPostJson "$sUrl/api/tasks/batch" @{
            client_name = $tUser.Text.Trim()
            items = $valid
        }
        $batchCreated = @()
        if ($null -ne $batch -and $null -ne $batch.created) {
            $batchCreated = @($batch.created | Where-Object { $null -ne $_ })
        }
        [System.Windows.Forms.MessageBox]::Show("已批量同步 $($batchCreated.Count) 条报价任务到 Mac！", "上传成功", "OK", "Information")
        Start-BackgroundPoll
    } catch {
        [System.Windows.Forms.MessageBox]::Show("上传解析失败: $($_.Exception.Message)", "错误", "OK", "Error")
    }
})

$bgWorker = New-Object System.ComponentModel.BackgroundWorker
$bgWorker.Add_DoWork({
    param($sender, $e)
    $argsMap = $e.Argument
    $sUrl = $argsMap.server
    $sinceSeq = [int]$argsMap.seq
    $resDir = $argsMap.result_dir
    $stPath = $argsMap.state_path
    $bomEnc = New-Object System.Text.UTF8Encoding($true)
    $noBomEnc = New-Object System.Text.UTF8Encoding($false)

    $pollHttp = New-Object System.Net.Http.HttpClient
    $pollHttp.Timeout = [TimeSpan]::FromSeconds(3)
    try {
        $resp = $pollHttp.GetAsync("$sUrl/api/tasks").GetAwaiter().GetResult()
        $bytes = $resp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
        if (-not $resp.IsSuccessStatusCode) { throw "HTTP $([int]$resp.StatusCode)" }
        $rawTasks = [System.Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
        $tasks = @()
        if ($null -ne $rawTasks) {
            $tasks = @($rawTasks | Where-Object { $null -ne $_ -and $_.task_id })
        }

        $syncResp = $pollHttp.GetAsync("$sUrl/api/sync/completed?since_seq=$sinceSeq").GetAwaiter().GetResult()
        $syncBytes = $syncResp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
        if (-not $syncResp.IsSuccessStatusCode) { throw "HTTP $([int]$syncResp.StatusCode)" }
        $syncData = [System.Text.Encoding]::UTF8.GetString($syncBytes) | ConvertFrom-Json
        $newTasks = @()
        if ($null -ne $syncData -and $null -ne $syncData.tasks) {
            $newTasks = @($syncData.tasks | Where-Object { $null -ne $_ -and $_.task_id })
        }
        $syncedCount = 0
        $newSeq = $sinceSeq

        if ($newTasks.Count -gt 0) {
            foreach ($t in $newTasks) {
                $akUrl = if ($t.ak_frontend_url) { $t.ak_frontend_url } else { $t.ak_direct_url }
                try {
                    $qResp = $pollHttp.GetAsync("$sUrl/api/tasks/$($t.task_id)/quote.xlsx").GetAwaiter().GetResult()
                    if ($qResp.IsSuccessStatusCode) {
                        $qBytes = $qResp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
                        [System.IO.File]::WriteAllBytes((Join-Path $resDir "报价单_$($t.task_id).xlsx"), $qBytes)
                    }
                } catch {}

                $line = "[$($t.updated_at)] $($t.task_id) | SKU: $($t.main_sku) | 报价: `$$($t.quote_usd) | 渠道: $($t.channel) | AK链接: $akUrl | 来源: $($t.url)`r`n"
                $txtPath = Join-Path $resDir "AK链接汇总.txt"
                if (-not (Test-Path $txtPath) -or ((Get-Item $txtPath).Length -eq 0)) {
                    [System.IO.File]::WriteAllText($txtPath, $line, $bomEnc)
                } else {
                    [System.IO.File]::AppendAllText($txtPath, $line, $noBomEnc)
                }
                $syncedCount++
                if ([int]$t.completed_seq -gt $newSeq) { $newSeq = [int]$t.completed_seq }
            }
            try {
                $csvResp = $pollHttp.GetAsync("$sUrl/api/export/results.csv").GetAwaiter().GetResult()
                if ($csvResp.IsSuccessStatusCode) {
                    $csvBytes = $csvResp.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
                    [System.IO.File]::WriteAllBytes((Join-Path $resDir "AK链接汇总.csv"), $csvBytes)
                }
            } catch {}
            @{ last_seq = $newSeq } | ConvertTo-Json | ForEach-Object {
                [System.IO.File]::WriteAllText($stPath, $_, $bomEnc)
            }
        }
        $e.Result = @{ ok = $true; tasks = $tasks; synced = $syncedCount; seq = $newSeq }
    } catch {
        $e.Result = @{ ok = $false; error = $_.Exception.Message }
    } finally {
        $pollHttp.Dispose()
    }
})

$bgWorker.Add_RunWorkerCompleted({
    param($sender, $e)
    $res = $e.Result
    if ($res -and $res.ok) {
        if ($res.seq -gt $script:LastSeq) { $script:LastSeq = [int]$res.seq }
        $grid.Rows.Clear()
        $taskRows = @()
        if ($null -ne $res.tasks) {
            $taskRows = @($res.tasks | Where-Object { $null -ne $_ -and $_.task_id })
        }
        foreach ($t in $taskRows) {
            $ak = if ($t.ak_frontend_url) { $t.ak_frontend_url } elseif ($t.ak_direct_url) { $t.ak_direct_url } else { "-" }
            $sku = if ($t.main_sku) { $t.main_sku } else { "-" }
            $ch = if ($t.channel) { $t.channel } else { "-" }
            [void]$grid.Rows.Add($t.task_id, $t.status, "`$$($t.quote_usd)", $ch, $sku, $ak, $t.updated_at)
        }
        $lblSyncState.ForeColor = [System.Drawing.Color]::FromArgb(4, 120, 87)
        if ($res.synced -gt 0) {
            $lblSyncState.Text = "已自动回传 $($res.synced) 条 AK 链接到结果文件夹！"
        } else {
            $lblSyncState.Text = "Mac 实时同步正常 (已同步序列 #$($script:LastSeq))"
        }
    } else {
        $lblSyncState.ForeColor = [System.Drawing.Color]::FromArgb(185, 28, 28)
        $lblSyncState.Text = "等待连接 Mac 中央节点..."
    }
})

function Start-BackgroundPoll {
    if (-not $bgWorker.IsBusy) {
        $bgWorker.RunWorkerAsync(@{
            server = $tSrv.Text.Trim().TrimEnd("/")
            seq = $script:LastSeq
            result_dir = $ResultDir
            state_path = $StatePath
        })
    }
}

$btnRefresh.Add_Click({ Start-BackgroundPoll })

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 3000
$timer.Add_Tick({ Start-BackgroundPoll })
$timer.Start()
Start-BackgroundPoll
$form.ShowDialog() | Out-Null
'''


def _render_python_gui(server_url: str) -> str:
    return f'''# -*- coding: utf-8 -*-
import json
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import webbrowser
import requests

SERVER_DEFAULT = {json.dumps(server_url)}
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULT_DIR = os.path.join(BASE_DIR, "已完成结果")
STATE_PATH = os.path.join(BASE_DIR, "sync_state.json")
os.makedirs(RESULT_DIR, exist_ok=True)


class ClientApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("跨境采集与报价协同客户端 (Python UTF-8版)")
        self.geometry("1020x700")
        self.configure(bg="#f5f7fa")

        self.server_var = tk.StringVar(value=SERVER_DEFAULT)
        self.user_var = tk.StringVar(value=os.environ.get("COMPUTERNAME") or "Win-Workstation")
        self.url_var = tk.StringVar()
        self.cost_var = tk.StringVar(value="65")
        self.weight_var = tk.StringVar(value="680")
        self.unit_var = tk.StringVar(value="g")
        self.margin_var = tk.StringVar(value="20")
        self.rate_var = tk.StringVar(value="6.66")
        self.direct_var = tk.StringVar()
        self.cat_var = tk.StringVar(value="自动判断")
        self.ship_var = tk.StringVar(value="普货 包邮")
        self.pref_var = tk.StringVar(value="Aliexpress 普货")
        self.preview_var = tk.StringVar(value="输入成本与克重后可点击【算价预览】")
        self.last_seq = self._load_seq()

        self._build_ui()
        self._start_poll()

    def _load_seq(self):
        if os.path.exists(STATE_PATH):
            try:
                with open(STATE_PATH, "r", encoding="utf-8-sig") as f:
                    return int(json.load(f).get("last_seq") or 0)
            except Exception:
                pass
        return 0

    def _save_seq(self, seq):
        with open(STATE_PATH, "w", encoding="utf-8-sig") as f:
            json.dump({{"last_seq": seq}}, f)

    def _build_ui(self):
        header = tk.Frame(self, bg="#1d4ed8", height=62)
        header.pack(fill=tk.X)
        tk.Label(header, text="采集与智能报价协同客户端", font=("Microsoft YaHei UI", 13, "bold"), fg="white", bg="#1d4ed8").pack(anchor="w", padx=18, pady=(10, 2))
        tk.Label(header, text="同步上传至 Mac 中央节点 · 自动算价/刊登 · 实时回传 AK 链接到本地已完成结果目录", font=("Microsoft YaHei UI", 9), fg="#dbeafe", bg="#1d4ed8").pack(anchor="w", padx=18, pady=(0, 8))

        card = tk.LabelFrame(self, text=" 上传采集地址与报价 ", bg="white", padx=12, pady=10)
        card.pack(fill=tk.X, padx=16, pady=12)

        r1 = tk.Frame(card, bg="white"); r1.pack(fill=tk.X, pady=3)
        tk.Label(r1, text="Mac 地址:", bg="white", width=10, anchor="w").pack(side=tk.LEFT)
        tk.Entry(r1, textvariable=self.server_var, width=30).pack(side=tk.LEFT, padx=(0, 14))
        tk.Label(r1, text="终端标识:", bg="white", width=10, anchor="w").pack(side=tk.LEFT)
        tk.Entry(r1, textvariable=self.user_var, width=22).pack(side=tk.LEFT)
        tk.Button(r1, text="打开网页版", command=lambda: webbrowser.open(self.server_var.get().strip())).pack(side=tk.RIGHT)

        r2 = tk.Frame(card, bg="white"); r2.pack(fill=tk.X, pady=4)
        tk.Label(r2, text="采集地址:", bg="white", width=10, anchor="w").pack(side=tk.LEFT)
        tk.Entry(r2, textvariable=self.url_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        r3 = tk.Frame(card, bg="white"); r3.pack(fill=tk.X, pady=4)
        for lbl, var, w in [("成本(CNY):", self.cost_var, 8), ("重量:", self.weight_var, 8)]:
            tk.Label(r3, text=lbl, bg="white").pack(side=tk.LEFT)
            tk.Entry(r3, textvariable=var, width=w).pack(side=tk.LEFT, padx=(2, 6))
        ttk.Combobox(r3, textvariable=self.unit_var, values=("g", "kg"), width=4, state="readonly").pack(side=tk.LEFT, padx=(0, 10))
        for lbl, var, w in [("利润率(%):", self.margin_var, 6), ("汇率:", self.rate_var, 6), ("或直接报价($):", self.direct_var, 9)]:
            tk.Label(r3, text=lbl, bg="white").pack(side=tk.LEFT)
            tk.Entry(r3, textvariable=var, width=w).pack(side=tk.LEFT, padx=(2, 10))
        tk.Button(r3, text="算价预览", command=self.preview_quote).pack(side=tk.LEFT)

        r3b = tk.Frame(card, bg="white"); r3b.pack(fill=tk.X, pady=3)
        tk.Label(r3b, text="AK 分类:", bg="white", width=10, anchor="w").pack(side=tk.LEFT)
        ttk.Combobox(r3b, textvariable=self.cat_var, values=("自动判断", "阅读镜(Reading Glasses)", "太阳镜(Sunglasses)", "戒指(Rings)", "厨房收纳用品(Kitchen Storage & Organization)", "收纳篮(Storage Baskets)", "手机包/手机壳(Mobile Phone Cases & Covers)"), width=24).pack(side=tk.LEFT, padx=(0, 12))
        tk.Label(r3b, text="运费模板:", bg="white").pack(side=tk.LEFT)
        ttk.Combobox(r3b, textvariable=self.ship_var, values=("普货 包邮", "菜鸟特货包邮", "带电包邮模板", "巴西仿牌-包邮", "普货 运费自动计算", "特货 运费自动计算", "电池 运费自动计算"), width=18).pack(side=tk.LEFT, padx=(4, 12))
        tk.Label(r3b, text="报价渠道:", bg="white").pack(side=tk.LEFT)
        ttk.Combobox(r3b, textvariable=self.pref_var, values=("Aliexpress 普货", "普货最低", "全场最低", "带电最低", "特货最低"), width=14, state="readonly").pack(side=tk.LEFT, padx=4)

        tk.Label(card, textvariable=self.preview_var, bg="white", fg="#1d4ed8", anchor="w").pack(fill=tk.X, pady=3)

        r4 = tk.Frame(card, bg="white"); r4.pack(fill=tk.X, pady=4)
        tk.Button(r4, text="同步到 Mac 并执行采集", bg="#1d4ed8", fg="white", padx=14, pady=4, command=self.submit_task).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(r4, text="上传报价表(.xlsm/.xlsx/.csv)", padx=12, pady=4, command=self.upload_file).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(r4, text="刷新列表", padx=10, pady=4, command=self.fetch_tasks).pack(side=tk.LEFT)

        frame = tk.Frame(self, bg="white"); frame.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 14))
        cols = ("task_id", "status", "quote", "channel", "sku", "ak_url", "updated_at")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings")
        for c, h, w in [("task_id", "任务编号", 120), ("status", "状态", 90), ("quote", "报价($)", 75), ("channel", "渠道", 110), ("sku", "主SKU", 100), ("ak_url", "AK链接(双击打开)", 260), ("updated_at", "时间", 130)]:
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w)
        self.tree.bind("<Double-1>", self._on_double_click)
        sb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    def _on_double_click(self, _evt):
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0], "values")
        ak = vals[5] if len(vals) > 5 else ""
        if isinstance(ak, str) and ak.startswith("http"):
            self.clipboard_clear()
            self.clipboard_append(ak)
            webbrowser.open(ak)
            messagebox.showinfo("AK 链接已复制", ak)

    def preview_quote(self):
        try:
            body = {{
                "cost_cny": float(self.cost_var.get()),
                "weight_value": float(self.weight_var.get()),
                "weight_unit": self.unit_var.get(),
                "margin_pct": float(self.margin_var.get()),
                "exchange_rate": float(self.rate_var.get()),
                "country": "巴西",
                "preference": self.pref_var.get(),
            }}
        except ValueError:
            messagebox.showwarning("参数错误", "成本、重量、利润率和汇率必须是有效数字")
            return
        def _do():
            try:
                r = requests.post(f"{{self.server_var.get().strip().rstrip('/')}}/api/quote/calculate", json=body, timeout=5)
                d = r.json()
                if r.ok:
                    rec = d["recommended"]
                    self.after(0, lambda: self.preview_var.set(f"推荐报价: ${{rec['quote_usd']}} | 线路: {{rec['channel']}} | 运费: ¥{{rec['freight_cny']}} | 利润: ¥{{rec['profit_cny']}}"))
                else:
                    self.after(0, lambda: messagebox.showwarning("提示", d.get("error", r.text)))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("错误", str(e)))
        threading.Thread(target=_do, daemon=True).start()

    def submit_task(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("提示", "请输入采集地址")
            return
        payload = {{
            "client_name": self.user_var.get().strip(),
            "url": url,
            "shipping_template": self.ship_var.get().strip(),
            "category": self.cat_var.get().strip(),
        }}
        try:
            if self.direct_var.get().strip():
                payload["quote_usd"] = float(self.direct_var.get().strip())
            else:
                payload.update({{
                    "cost_cny": float(self.cost_var.get()),
                    "weight_value": float(self.weight_var.get()),
                    "weight_unit": self.unit_var.get(),
                    "margin_pct": float(self.margin_var.get()),
                    "exchange_rate": float(self.rate_var.get()),
                    "preference": self.pref_var.get(),
                }})
        except ValueError:
            messagebox.showwarning("参数错误", "请输入合法的数字格式")
            return
        def _do():
            try:
                r = requests.post(f"{{self.server_var.get().strip().rstrip('/')}}/api/tasks", json=payload, timeout=5)
                if r.ok:
                    t = r.json()["task"]
                    self.after(0, lambda: (self.url_var.set(""), messagebox.showinfo("成功", f"已同步至 Mac: {{t['task_id']}} (报价 ${{t['quote_usd']}})")))
                    self.fetch_tasks()
                else:
                    self.after(0, lambda: messagebox.showerror("失败", r.text))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("连接错误", str(e)))
        threading.Thread(target=_do, daemon=True).start()

    def upload_file(self):
        fp = filedialog.askopenfilename(filetypes=[("报价表", "*.xlsm *.xlsx *.csv")])
        if not fp:
            return
        def _do():
            try:
                base = self.server_var.get().strip().rstrip("/")
                orig_name = os.path.basename(fp)
                with open(fp, "rb") as f:
                    files = {{"file": (orig_name, f)}}
                    data = {{
                        "original_filename": orig_name,
                        "fallback_url": self.url_var.get().strip(),
                        "preference": self.pref_var.get(),
                        "shipping_template": self.ship_var.get().strip(),
                        "category": self.cat_var.get().strip(),
                    }}
                    r = requests.post(f"{{base}}/api/quote/parse-file", files=files, data=data, timeout=10)
                if not r.ok:
                    self.after(0, lambda: messagebox.showerror("解析失败", r.text))
                    return
                items = [x for x in r.json().get("items", []) if (x.get("url") or "").startswith("http")]
                if not items:
                    self.after(0, lambda: messagebox.showwarning("缺少链接", "请先在采集地址框填入链接后重试"))
                    return
                rb = requests.post(f"{{base}}/api/tasks/batch", json={{"client_name": self.user_var.get().strip(), "items": items}}, timeout=10)
                if rb.ok:
                    self.after(0, lambda: messagebox.showinfo("批量成功", f"已同步 {{len(rb.json().get('created', []))}} 条任务到 Mac"))
                    self.fetch_tasks()
                else:
                    self.after(0, lambda: messagebox.showerror("提交失败", rb.text))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("错误", str(e)))
        threading.Thread(target=_do, daemon=True).start()

    def fetch_tasks(self):
        def _do():
            base = self.server_var.get().strip().rstrip("/")
            try:
                r = requests.get(f"{{base}}/api/tasks", timeout=4)
                if r.ok:
                    self.after(0, lambda: self._update_table(r.json()))
                rs = requests.get(f"{{base}}/api/sync/completed?since_seq={{self.last_seq}}", timeout=4)
                if rs.ok:
                    new_tasks = rs.json().get("tasks") or []
                    if new_tasks:
                        txt_path = os.path.join(RESULT_DIR, "AK链接汇总.txt")
                        need_bom = (not os.path.exists(txt_path)) or (os.path.getsize(txt_path) == 0)
                        with open(txt_path, "a", encoding="utf-8-sig" if need_bom else "utf-8", newline="") as tf:
                            for t in new_tasks:
                                ak_u = t.get("ak_frontend_url") or t.get("ak_direct_url") or ""
                                tf.write(f"[{{t.get('updated_at')}}] {{t.get('task_id')}} | SKU: {{t.get('main_sku')}} | 报价: ${{t.get('quote_usd')}} | AK链接: {{ak_u}} | 来源: {{t.get('url')}}\\r\\n")
                                try:
                                    rq = requests.get(f"{{base}}/api/tasks/{{t['task_id']}}/quote.xlsx", timeout=5)
                                    if rq.ok:
                                        with open(os.path.join(RESULT_DIR, f"报价单_{{t['task_id']}}.xlsx"), "wb") as qf:
                                            qf.write(rq.content)
                                except Exception:
                                    pass
                                seq = int(t.get("completed_seq") or 0)
                                if seq > self.last_seq:
                                    self.last_seq = seq
                        try:
                            rc = requests.get(f"{{base}}/api/export/results.csv", timeout=5)
                            if rc.ok:
                                with open(os.path.join(RESULT_DIR, "AK链接汇总.csv"), "wb") as cf:
                                    cf.write(rc.content)
                        except Exception:
                            pass
                        self._save_seq(self.last_seq)
            except Exception:
                pass
        threading.Thread(target=_do, daemon=True).start()

    def _update_table(self, tasks):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for t in tasks:
            ak = t.get("ak_frontend_url") or t.get("ak_direct_url") or "-"
            self.tree.insert("", tk.END, values=(
                t.get("task_id"),
                t.get("status"),
                f"${{t.get('quote_usd')}}",
                t.get("channel") or "-",
                t.get("main_sku") or "-",
                ak,
                t.get("updated_at"),
            ))

    def _start_poll(self):
        self.fetch_tasks()
        self.after(3000, self._start_poll)


if __name__ == "__main__":
    ClientApp().mainloop()
'''


def _render_readme(server_url: str) -> str:
    return (
        "【跨境采集与智能报价协同系统 - Windows 客户端使用说明】\r\n\r\n"
        f"1. 当前 Mac 中央处理器局域网地址：{server_url}\r\n"
        "   请确保 Windows 电脑与 Mac 处于同一 Wi-Fi / 局域网。\r\n\r\n"
        "2. 三种零门槛使用方式（任选其一，均已严格处理 UTF-8 BOM 编码，Windows Excel/终端绝不乱码）：\r\n\r\n"
        "   [方式一 · 最推荐] 双击【1_打开工作台并开启自动同步.bat】\r\n"
        "   - 自动弹出网页端完整工作台（支持 1688/淘宝等采集链接、成本+克重按《新报价表》实时算价、下载已填充报价单、拖拽上传 Excel）；\r\n"
        "   - 同时后台开启本地目录双向自动同步：\r\n"
        "     * 把填好的《新报价表20230504(3).xlsm》或批量表放进【待上传报价表】文件夹（可附带同名 .url.txt 写上采集地址），自动上传至 Mac；\r\n"
        "     * Mac 制作完成生成 AK 链接后，自动回传写入【已完成结果\\AK链接汇总.csv】(UTF-8 BOM) 及【报价单_任务号.xlsx】。\r\n\r\n"
        "   [方式二] 双击【2_独立桌面窗口客户端.bat】\r\n"
        "   - 无需安装 Python，直接打开 Windows 原生桌面窗口录入/批量粘贴链接、算价、上传表格，并自动把完成的 AK 链接同步到【已完成结果】。\r\n\r\n"
        "   [方式三] 浏览器直接访问：\r\n"
        f"   - 双击【打开网页版.url】或访问 {server_url}\r\n"
    )


def get_client_files_map(server_url: str) -> Dict[str, bytes]:
    clean_url = (server_url or "http://127.0.0.1:8888").rstrip("/")
    config_bytes = json.dumps({"server_url": clean_url}, ensure_ascii=False, indent=2).encode("utf-8")

    files: Dict[str, bytes] = {
        "1_打开工作台并开启自动同步.bat": BAT_LAUNCHER_SYNC.encode("ascii"),
        "2_独立桌面窗口客户端.bat": BAT_LAUNCHER_GUI.encode("ascii"),
        "win_sync_agent.ps1": PS1_SYNC_AGENT.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8-sig"),
        "win_client_ui.ps1": PS1_WIN_UI.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8-sig"),
        "client_gui.py": _render_python_gui(clean_url).encode("utf-8"),
        "config.json": config_bytes,
        "使用说明.txt": _render_readme(clean_url).encode("utf-8-sig"),
        "打开网页版.url": f"[InternetShortcut]\r\nURL={clean_url}\r\n".encode("utf-8"),
        "批量采集上传模板.csv": generate_batch_template_csv_utf8_bom(),
        "批量采集上传模板.xlsx": generate_batch_template_xlsx_bytes(),
    }

    if os.path.exists(DEFAULT_TEMPLATE_PATH):
        with open(DEFAULT_TEMPLATE_PATH, "rb") as f:
            files["模板_新报价表20230504(3).xlsm"] = f.read()
    return files


def sync_dist_client_dir(server_url: str) -> str:
    """Materialize dist_client/ directory and write mabang_client_win.zip on disk."""
    os.makedirs(DIST_DIR, exist_ok=True)
    os.makedirs(os.path.join(DIST_DIR, "待上传报价表"), exist_ok=True)
    os.makedirs(os.path.join(DIST_DIR, "已上传备份"), exist_ok=True)
    os.makedirs(os.path.join(DIST_DIR, "已完成结果"), exist_ok=True)

    for rel_name, content in get_client_files_map(server_url).items():
        target_path = os.path.join(DIST_DIR, rel_name)
        if os.path.lexists(target_path):
            os.unlink(target_path)
        with open(target_path, "wb") as f:
            f.write(content)

    # Remove stale legacy bat if present so users see the clean new launchers
    legacy_bat = os.path.join(DIST_DIR, "1688采集客户端.bat")
    if os.path.exists(legacy_bat):
        try:
            os.remove(legacy_bat)
        except Exception:
            pass

    zip_path = os.path.join(BASE_DIR, "mabang_client_win.zip")
    if os.path.lexists(zip_path):
        os.unlink(zip_path)
    with open(zip_path, "wb") as f:
        f.write(build_client_zip_bytes(server_url))
    return zip_path


def build_client_zip_bytes(server_url: str) -> bytes:
    """Build ZIP archive in-memory with explicit UTF-8 filename flag (0x800) for Windows Explorer."""
    bio = io.BytesIO()
    files = get_client_files_map(server_url)
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in ("待上传报价表/", "已上传备份/", "已完成结果/"):
            zi = zipfile.ZipInfo(folder)
            zi.flag_bits |= 0x800
            zf.writestr(zi, b"")
        for rel_name, content in files.items():
            zi = zipfile.ZipInfo(rel_name)
            zi.flag_bits |= 0x800
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, content)
    return bio.getvalue()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build Windows client bundle (dist_client/ & mabang_client_win.zip)")
    parser.add_argument("--url", default=os.getenv("SERVER_URL", "http://127.0.0.1:8888"), help="Mac LAN Hub URL")
    args = parser.parse_args()
    out_zip = sync_dist_client_dir(args.url)
    print(f"Built Windows client package for {args.url}: {out_zip}")
