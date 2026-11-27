[CmdletBinding()]
param(
    [string]$ApiBase = 'https://vnpcqhkaz6.execute-api.us-east-1.amazonaws.com',
    [string]$CognitoBase = 'https://ai-agent-novamind-dev.auth.us-east-1.amazoncognito.com',
    [string]$ClientId = '1bgcr0ac91gumgpngtprhuk1em',
    [string]$UserPoolId = 'us-east-1_W9OkLGw3G',
    [string]$RedirectUri = 'https://d1m6en16q5ajat.cloudfront.net'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:AuthenticationDiagnostic = [pscustomobject]@{
    Stage = 'Browser initialization'
    HttpStatus = $null
    ExceptionType = 'NotStarted'
}

function Get-HttpStatus {
    param(
        [Parameter(Mandatory)]
        [string]$Endpoint,
        [AllowEmptyString()]
        [string]$AccessToken = ''
    )

    $request = [System.Net.HttpWebRequest]::Create($Endpoint)
    $request.Method = 'GET'
    $request.Timeout = 15000
    $request.ReadWriteTimeout = 15000
    $request.UserAgent = 'NovaMind-AdminAuthorization-Test/1.0'
    if ($AccessToken) {
        $request.Headers[[System.Net.HttpRequestHeader]::Authorization] = "Bearer $AccessToken"
    }

    try {
        $response = [System.Net.HttpWebResponse]$request.GetResponse()
        try {
            return [int]$response.StatusCode
        }
        finally {
            $response.Close()
        }
    }
    catch [System.Net.WebException] {
        if ($_.Exception.Response -is [System.Net.HttpWebResponse]) {
            $response = [System.Net.HttpWebResponse]$_.Exception.Response
            try {
                return [int]$response.StatusCode
            }
            finally {
                $response.Close()
            }
        }
        return $null
    }
}

function Write-Result {
    param(
        [Parameter(Mandatory)]
        [string]$Endpoint,
        [Nullable[int]]$StatusCode,
        [Parameter(Mandatory)]
        [int]$ExpectedStatus
    )

    $passed = $StatusCode -eq $ExpectedStatus
    $status = if ($null -eq $StatusCode) { 'NO_RESPONSE' } else { $StatusCode }
    $outcome = if ($passed) { 'PASS' } else { 'FAIL' }
    [Console]::Out.WriteLine("$Endpoint HTTP $status $outcome")
    return $passed
}

function Set-AuthenticationDiagnostic {
    param(
        [Parameter(Mandatory)]
        [string]$Stage,
        [Nullable[int]]$HttpStatus,
        [Parameter(Mandatory)]
        [string]$ExceptionType
    )

    $script:AuthenticationDiagnostic = [pscustomobject]@{
        Stage = $Stage
        HttpStatus = $HttpStatus
        ExceptionType = $ExceptionType
    }

    return
}

function Write-AuthenticationDiagnostic {
    param(
        [Parameter(Mandatory)]
        [string]$Stage,
        [Nullable[int]]$HttpStatus,
        [Parameter(Mandatory)]
        [string]$Outcome,
        [Parameter(Mandatory)]
        [string]$ExceptionType
    )

    $status = if ($null -eq $HttpStatus) { 'NO_RESPONSE' } else { $HttpStatus }
    [Console]::Out.WriteLine("$Stage HTTP $status $Outcome $ExceptionType")
    return
}

function Write-AuthenticationFailure {
    Write-AuthenticationDiagnostic `
        -Stage $script:AuthenticationDiagnostic.Stage `
        -HttpStatus $script:AuthenticationDiagnostic.HttpStatus `
        -Outcome 'FAIL' `
        -ExceptionType $script:AuthenticationDiagnostic.ExceptionType
    exit 1
}

function Get-OptionalProperty {
    param(
        [AllowNull()]
        [object]$InputObject,
        [Parameter(Mandatory)]
        [string]$Name
    )

    if ($null -eq $InputObject) {
        return $null
    }
    $property = $InputObject.PSObject.Properties[$Name]
    if ($null -eq $property) {
        return $null
    }
    return $property.Value
}

function ConvertTo-FormUrlEncoded {
    param(
        [Parameter(Mandatory)]
        [hashtable]$Values
    )

    return ($Values.GetEnumerator() | ForEach-Object {
            [System.Uri]::EscapeDataString([string]$_.Key) + '=' +
            [System.Uri]::EscapeDataString([string]$_.Value)
        }) -join '&'
}

function New-UrlSafeRandomValue {
    param(
        [Parameter(Mandatory)]
        [ValidateRange(32, 96)]
        [int]$ByteLength
    )

    $bytes = New-Object byte[] $ByteLength
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $generator.GetBytes($bytes)
    }
    finally {
        $generator.Dispose()
    }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Get-CodeChallenge {
    param(
        [Parameter(Mandatory)]
        [string]$Verifier
    )

    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $digest = $sha256.ComputeHash([System.Text.Encoding]::ASCII.GetBytes($Verifier))
    }
    finally {
        $sha256.Dispose()
    }
    return [Convert]::ToBase64String($digest).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Get-CallbackParameters {
    param(
        [Parameter(Mandatory)]
        [string]$CallbackUrl,
        [Parameter(Mandatory)]
        [string]$ExpectedRedirectUri,
        [Parameter(Mandatory)]
        [string]$ExpectedState
    )

    try {
        $callback = [Uri]$CallbackUrl
        $expected = [Uri]$ExpectedRedirectUri
        if (
            $callback.Scheme -ne $expected.Scheme -or
            $callback.Host -ne $expected.Host -or
            $callback.Port -ne $expected.Port -or
            $callback.AbsolutePath -ne $expected.AbsolutePath
        ) {
            return $null
        }
        $query = [System.Web.HttpUtility]::ParseQueryString($callback.Query)
        $code = $query.Get('code')
        $state = $query.Get('state')
        if ([string]::IsNullOrWhiteSpace($code) -or $state -cne $ExpectedState) {
            return $null
        }
        return [pscustomobject]@{ Code = $code }
    }
    catch {
        return $null
    }
}

function Get-AccessToken {
    param(
        [Parameter(Mandatory)]
        [string]$AuthorizationCode,
        [Parameter(Mandatory)]
        [string]$Verifier,
        [Parameter(Mandatory)]
        [string]$TokenEndpoint,
        [Parameter(Mandatory)]
        [string]$OAuthClientId,
        [Parameter(Mandatory)]
        [string]$OAuthRedirectUri
    )

    $body = ConvertTo-FormUrlEncoded @{
        grant_type = 'authorization_code'
        client_id = $OAuthClientId
        code = $AuthorizationCode
        redirect_uri = $OAuthRedirectUri
        code_verifier = $Verifier
    }
    try {
        $request = [System.Net.HttpWebRequest]::Create($TokenEndpoint)
        $request.Method = 'POST'
        $request.ContentType = 'application/x-www-form-urlencoded'
        $request.Timeout = 15000
        $request.ReadWriteTimeout = 15000
        $request.ContentLength = [System.Text.Encoding]::UTF8.GetByteCount($body)
        $writer = New-Object System.IO.StreamWriter($request.GetRequestStream())
        try {
            $writer.Write($body)
        }
        finally {
            $writer.Dispose()
        }
        $response = [System.Net.HttpWebResponse]$request.GetResponse()
        try {
            $tokenStatus = [int]$response.StatusCode
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
            try {
                $payload = $reader.ReadToEnd() | ConvertFrom-Json
            }
            finally {
                $reader.Dispose()
            }
        }
        finally {
            $response.Close()
        }
    }
    catch [System.Net.WebException] {
        $status = $null
        if ($_.Exception.Response -is [System.Net.HttpWebResponse]) {
            $status = [int]([System.Net.HttpWebResponse]$_.Exception.Response).StatusCode
            $_.Exception.Response.Close()
        }
        Set-AuthenticationDiagnostic -Stage 'Token exchange' -HttpStatus $status -ExceptionType $_.Exception.GetType().Name
        return $null
    }
    catch {
        Set-AuthenticationDiagnostic -Stage 'Token exchange' -HttpStatus $null -ExceptionType $_.Exception.GetType().Name
        return $null
    }
    $accessToken = Get-OptionalProperty -InputObject $payload -Name 'access_token'
    if ([string]::IsNullOrWhiteSpace($accessToken)) {
        Set-AuthenticationDiagnostic -Stage 'Token exchange' -HttpStatus $tokenStatus -ExceptionType 'MissingAccessToken'
        return $null
    }
    Write-AuthenticationDiagnostic -Stage 'Token exchange' -HttpStatus $tokenStatus -Outcome 'PASS' -ExceptionType 'None'
    return [string]$accessToken
}

function Get-JwtClaims {
    param(
        [Parameter(Mandatory)]
        [string]$Token
    )

    try {
        $parts = $Token.Split('.')
        if ($parts.Count -ne 3) {
            return $null
        }
        $payload = $parts[1].Replace('-', '+').Replace('_', '/')
        $paddingLength = (4 - ($payload.Length % 4)) % 4
        $payload = $payload.PadRight($payload.Length + $paddingLength, '=')
        return [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($payload)) | ConvertFrom-Json
    }
    catch {
        return $null
    }
}

function Get-ChromiumPath {
    $candidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "${env:ProgramFiles}\Microsoft\Edge\Application\msedge.exe",
        "${env:ProgramFiles}\Google\Chrome\Application\chrome.exe",
        "${env:LocalAppData}\Google\Chrome\Application\chrome.exe"
    )
    return $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}

function Get-LoopbackPort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    }
    finally {
        $listener.Stop()
    }
}

function Wait-ForDevToolsPage {
    param(
        [Parameter(Mandatory)]
        [int]$Port
    )

    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        try {
            $targets = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/list" -UseBasicParsing -ErrorAction Stop
            $page = $targets | Where-Object {
                (Get-OptionalProperty -InputObject $_ -Name 'type') -eq 'page' -and
                -not [string]::IsNullOrWhiteSpace((Get-OptionalProperty -InputObject $_ -Name 'webSocketDebuggerUrl'))
            } | Select-Object -First 1
            if ($null -ne $page) {
                return $page
            }
        }
        catch {
            # The local DevTools endpoint is still starting.
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    return $null
}

function Send-CdpCommand {
    param(
        [Parameter(Mandatory)]
        [System.Net.WebSockets.ClientWebSocket]$Socket,
        [Parameter(Mandatory)]
        [int]$Id,
        [Parameter(Mandatory)]
        [string]$Method,
        [hashtable]$Parameters = @{}
    )

    $message = @{ id = $Id; method = $Method; params = $Parameters } | ConvertTo-Json -Compress -Depth 8
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($message)
    $segment = [System.ArraySegment[byte]]::new($bytes)
    $Socket.SendAsync(
        $segment,
        [System.Net.WebSockets.WebSocketMessageType]::Text,
        $true,
        [Threading.CancellationToken]::None
    ).GetAwaiter().GetResult()
}

function Receive-CdpMessage {
    param(
        [Parameter(Mandatory)]
        [System.Net.WebSockets.ClientWebSocket]$Socket
    )

    $buffer = New-Object byte[] 65536
    $builder = New-Object System.Text.StringBuilder
    do {
        $result = $Socket.ReceiveAsync(
            [System.ArraySegment[byte]]::new($buffer),
            [Threading.CancellationToken]::None
        ).GetAwaiter().GetResult()
        if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
            return $null
        }
        [void]$builder.Append([System.Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count))
    } while (-not $result.EndOfMessage)
    return $builder.ToString() | ConvertFrom-Json
}

function Wait-ForCdpResponse {
    param(
        [Parameter(Mandatory)]
        [System.Net.WebSockets.ClientWebSocket]$Socket,
        [Parameter(Mandatory)]
        [int]$Id
    )

    do {
        $message = Receive-CdpMessage -Socket $Socket
        if ($null -eq $message) {
            return $null
        }
    } while ((Get-OptionalProperty -InputObject $message -Name 'id') -ne $Id)
    return $message
}

function Test-CdpResponseSuccess {
    param(
        [AllowNull()]
        [object]$Response
    )

    return $null -ne $Response -and $null -eq (Get-OptionalProperty -InputObject $Response -Name 'error')
}

function Wait-ForCdpCallback {
    param(
        [Parameter(Mandatory)]
        [System.Net.WebSockets.ClientWebSocket]$Socket,
        [Parameter(Mandatory)]
        [string]$ExpectedRedirectUri,
        [Parameter(Mandatory)]
        [string]$ExpectedState
    )

    while ($true) {
        $message = Receive-CdpMessage -Socket $Socket
        if ($null -eq $message) {
            Set-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -ExceptionType 'CdpSocketClosed'
            return $null
        }
        if ((Get-OptionalProperty -InputObject $message -Name 'method') -ne 'Network.requestWillBeSent') {
            continue
        }
        $parameters = Get-OptionalProperty -InputObject $message -Name 'params'
        $request = Get-OptionalProperty -InputObject $parameters -Name 'request'
        $url = Get-OptionalProperty -InputObject $request -Name 'url'
        if ([string]::IsNullOrWhiteSpace($url)) {
            continue
        }
        try {
            $callback = [Uri]$url
            $expected = [Uri]$ExpectedRedirectUri
            $isCallback = (
                $callback.Scheme -eq $expected.Scheme -and
                $callback.Host -eq $expected.Host -and
                $callback.Port -eq $expected.Port -and
                $callback.AbsolutePath -eq $expected.AbsolutePath
            )
        }
        catch {
            $isCallback = $false
        }
        if (-not $isCallback) {
            continue
        }
        $captured = Get-CallbackParameters `
            -CallbackUrl $url `
            -ExpectedRedirectUri $ExpectedRedirectUri `
            -ExpectedState $ExpectedState
        if ($null -eq $captured) {
            Set-AuthenticationDiagnostic -Stage 'PKCE state validation' -HttpStatus $null -ExceptionType 'InvalidCallbackStateOrCode'
            return $null
        }
        Set-AuthenticationDiagnostic -Stage 'PKCE state validation' -HttpStatus $null -ExceptionType 'Validated'
        Write-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -Outcome 'PASS' -ExceptionType 'None'
        Write-AuthenticationDiagnostic -Stage 'PKCE state validation' -HttpStatus $null -Outcome 'PASS' -ExceptionType 'None'
        return [pscustomobject]@{
            Code = [string](Get-OptionalProperty -InputObject $captured -Name 'Code')
        }
    }
}

function Get-AuthorizationCodeInBrowser {
    param(
        [Parameter(Mandatory)]
        [string]$AuthorizationUri,
        [Parameter(Mandatory)]
        [string]$ExpectedRedirectUri,
        [Parameter(Mandatory)]
        [string]$ExpectedState
    )

    Set-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -ExceptionType 'Pending'
    $browser = Get-ChromiumPath
    if ([string]::IsNullOrWhiteSpace($browser)) {
        Set-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -ExceptionType 'ChromiumBrowserNotFound'
        return $null
    }
    $port = Get-LoopbackPort
    $profile = Join-Path $env:TEMP ("novamind-pkce-" + [Guid]::NewGuid().ToString('N'))
    $process = $null
    $socket = $null
    try {
        $arguments = @(
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=$port",
            "--user-data-dir=$profile",
            '--incognito',
            '--no-first-run',
            '--no-default-browser-check',
            'about:blank'
        )
        $process = Start-Process -FilePath $browser -ArgumentList $arguments -PassThru -ErrorAction Stop
        $target = Wait-ForDevToolsPage -Port $port
        if ($null -eq $target) {
            Set-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -ExceptionType 'DevToolsEndpointUnavailable'
            return $null
        }
        $debuggerUrl = Get-OptionalProperty -InputObject $target -Name 'webSocketDebuggerUrl'
        if ([string]::IsNullOrWhiteSpace($debuggerUrl)) {
            Set-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -ExceptionType 'MissingDebuggerUrl'
            return $null
        }
        $socket = [System.Net.WebSockets.ClientWebSocket]::new()
        $socket.ConnectAsync([Uri]$debuggerUrl, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
        Send-CdpCommand -Socket $socket -Id 1 -Method 'Network.enable'
        $enableResponse = Wait-ForCdpResponse -Socket $socket -Id 1
        if (-not (Test-CdpResponseSuccess -Response $enableResponse)) {
            Set-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -ExceptionType 'NetworkEnableRejected'
            return $null
        }
        Write-AuthenticationDiagnostic -Stage 'Browser initialization' -HttpStatus $null -Outcome 'PASS' -ExceptionType 'None'
        Set-AuthenticationDiagnostic -Stage 'Cognito login navigation' -HttpStatus $null -ExceptionType 'Pending'
        Send-CdpCommand -Socket $socket -Id 2 -Method 'Page.navigate' -Parameters @{ url = $AuthorizationUri }
        $navigationResponse = Wait-ForCdpResponse -Socket $socket -Id 2
        if (-not (Test-CdpResponseSuccess -Response $navigationResponse)) {
            Set-AuthenticationDiagnostic -Stage 'Cognito login navigation' -HttpStatus $null -ExceptionType 'NavigationRejected'
            return $null
        }
        Write-AuthenticationDiagnostic -Stage 'Cognito login navigation' -HttpStatus $null -Outcome 'PASS' -ExceptionType 'None'
        Set-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -ExceptionType 'Pending'
        $callback = Wait-ForCdpCallback `
            -Socket $socket `
            -ExpectedRedirectUri $ExpectedRedirectUri `
            -ExpectedState $ExpectedState
        if ($null -eq $callback) {
            return $null
        }

        $code = Get-OptionalProperty -InputObject $callback -Name 'Code'
        if ([string]::IsNullOrWhiteSpace($code)) {
            Set-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -ExceptionType 'MissingAuthorizationCode'
            return $null
        }

        return [pscustomobject]@{
            Code = [string]$code
        }
    }
    catch {
        Set-AuthenticationDiagnostic `
            -Stage $script:AuthenticationDiagnostic.Stage `
            -HttpStatus $null `
            -ExceptionType $_.Exception.GetType().Name
        return $null
    }
    finally {
        try {
            if ($null -ne $socket) {
                [void]$socket.Dispose()
            }
        }
        catch {
        }
        try {
            if ($null -ne $process -and -not $process.HasExited) {
                [void]$process.Kill()
                [void]$process.WaitForExit()
            }
        }
        catch {
        }
        try {
            if (Test-Path -LiteralPath $profile) {
                Remove-Item -LiteralPath $profile -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
        }
    }
}

$base = $ApiBase.TrimEnd('/')
$endpoints = @(
    "$base/private/admin/status",
    "$base/private/admin/research-metrics"
)
$passed = $true

foreach ($endpoint in $endpoints) {
    $statusCode = Get-HttpStatus -Endpoint $endpoint
    $passed = (Write-Result -Endpoint $endpoint -StatusCode $statusCode -ExpectedStatus 401) -and $passed
}
if (-not $passed) {
    Write-AuthenticationDiagnostic -Stage 'Protected API authorization' -HttpStatus 401 -Outcome 'FAIL' -ExceptionType 'UnexpectedUnauthenticatedStatus'
    exit 1
}
Write-AuthenticationDiagnostic -Stage 'Protected API authorization' -HttpStatus 401 -Outcome 'PASS' -ExceptionType 'None'

$verifier = New-UrlSafeRandomValue -ByteLength 64
$state = New-UrlSafeRandomValue -ByteLength 32
$challenge = Get-CodeChallenge -Verifier $verifier
$authorizationUri = $CognitoBase.TrimEnd('/') + '/oauth2/authorize?' + (ConvertTo-FormUrlEncoded @{
        client_id = $ClientId
        response_type = 'code'
        redirect_uri = $RedirectUri
        scope = 'openid profile'
        state = $state
        code_challenge = $challenge
        code_challenge_method = 'S256'
    })

$callbackResults = @(Get-AuthorizationCodeInBrowser `
    -AuthorizationUri $authorizationUri `
    -ExpectedRedirectUri $RedirectUri `
    -ExpectedState $state)
$authorizationUri = $null
$challenge = $null
if ($callbackResults.Count -ne 1) {
    Set-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -ExceptionType 'UnexpectedCallbackResultCount'
    $verifier = $null
    $state = $null
    Write-AuthenticationFailure
}

$parameters = $callbackResults[0]
$authorizationCode = Get-OptionalProperty -InputObject $parameters -Name 'Code'
if ([string]::IsNullOrWhiteSpace($authorizationCode)) {
    Set-AuthenticationDiagnostic -Stage 'Callback capture' -HttpStatus $null -ExceptionType 'MissingAuthorizationCode'
    $parameters = $null
    $verifier = $null
    $state = $null
    Write-AuthenticationFailure
}
Set-AuthenticationDiagnostic -Stage 'Token exchange' -HttpStatus $null -ExceptionType 'Pending'
$accessToken = Get-AccessToken `
    -AuthorizationCode $authorizationCode `
    -Verifier $verifier `
    -TokenEndpoint ($CognitoBase.TrimEnd('/') + '/oauth2/token') `
    -OAuthClientId $ClientId `
    -OAuthRedirectUri $RedirectUri
$parameters = $null
$authorizationCode = $null
$verifier = $null
$state = $null
if ([string]::IsNullOrWhiteSpace($accessToken)) {
    Write-AuthenticationFailure
}

$claims = Get-JwtClaims -Token $accessToken
if ($null -eq $claims) {
    $accessToken = $null
    Set-AuthenticationDiagnostic -Stage 'User group validation' -HttpStatus $null -ExceptionType 'InvalidTokenClaims'
    Write-AuthenticationFailure
}
$tokenUse = Get-OptionalProperty -InputObject $claims -Name 'token_use'
$tokenClientId = Get-OptionalProperty -InputObject $claims -Name 'client_id'
$tokenIssuer = Get-OptionalProperty -InputObject $claims -Name 'iss'
$groups = @(Get-OptionalProperty -InputObject $claims -Name 'cognito:groups')
if (
    $tokenUse -cne 'access' -or
    $tokenClientId -cne $ClientId -or
    $tokenIssuer -cne "https://cognito-idp.us-east-1.amazonaws.com/$UserPoolId" -or
    -not ($groups -contains 'User') -or
    ($groups -contains 'Admin')
) {
    $accessToken = $null
    Set-AuthenticationDiagnostic -Stage 'User group validation' -HttpStatus $null -ExceptionType 'UserGroupRequirementNotMet'
    Write-AuthenticationFailure
}
Write-AuthenticationDiagnostic -Stage 'User group validation' -HttpStatus $null -Outcome 'PASS' -ExceptionType 'None'
$claims = $null
$tokenUse = $null
$tokenClientId = $null
$tokenIssuer = $null
$groups = $null

try {
    foreach ($endpoint in $endpoints) {
        $statusCode = Get-HttpStatus -Endpoint $endpoint -AccessToken $accessToken
        $passed = (Write-Result -Endpoint $endpoint -StatusCode $statusCode -ExpectedStatus 403) -and $passed
    }
}
finally {
    $accessToken = $null
}

if (-not $passed) {
    Write-AuthenticationDiagnostic -Stage 'Protected API authorization' -HttpStatus 403 -Outcome 'FAIL' -ExceptionType 'UnexpectedAuthenticatedStatus'
    exit 1
}
Write-AuthenticationDiagnostic -Stage 'Protected API authorization' -HttpStatus 403 -Outcome 'PASS' -ExceptionType 'None'
