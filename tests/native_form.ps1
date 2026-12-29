# 진짜 Windows 컨트롤이 있는 시험용 창. 어디로도 보내지 않고, 눌렸는지만 상태 파일에 적는다.
param([string]$State)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form -Property @{
    Text = 'LivePilot 시험 창'; Width = 560; Height = 420; TopMost = $true; StartPosition = 'Manual'
    Location = New-Object System.Drawing.Point(500, 260); Font = New-Object System.Drawing.Font('Malgun Gothic', 14)
}
$message = New-Object System.Windows.Forms.TextBox -Property @{ Left = 30; Top = 30; Width = 480 }
$password = New-Object System.Windows.Forms.TextBox -Property @{ Left = 30; Top = 100; Width = 480; UseSystemPasswordChar = $true }
$send = New-Object System.Windows.Forms.Button -Property @{ Text = '보내기'; Left = 30; Top = 180; Width = 200; Height = 60 }
$plain = New-Object System.Windows.Forms.Button -Property @{ Text = '미리보기'; Left = 260; Top = 180; Width = 200; Height = 60 }
$form.Controls.AddRange(@($message, $password, $send, $plain))
$script:sent = 0; $script:previews = 0

$save = {
    $spot = { param($c) $p = $c.PointToScreen((New-Object System.Drawing.Point(($c.Width / 2), ($c.Height / 2)))); , @($p.X, $p.Y) }
    $data = @{
        message = $message.Text; password = $password.Text; sent = $script:sent; previews = $script:previews
        at = @{ message = (& $spot $message); password = (& $spot $password); send = (& $spot $send); plain = (& $spot $plain) }
    }
    # 이모지는 두 번에 나뉘어 들어오므로 반쪽 글자에서 멈추지 않는 인코딩을 쓴다
    [IO.File]::WriteAllText($State, ($data | ConvertTo-Json -Compress -Depth 5), (New-Object Text.UTF8Encoding($false, $false)))
}
$send.Add_Click({ $script:sent++; & $save })
$plain.Add_Click({ $script:previews++; & $save })
$message.Add_TextChanged($save)
$password.Add_TextChanged($save)
$form.Add_Shown({ $form.Activate(); & $save })
[void]$form.ShowDialog()
