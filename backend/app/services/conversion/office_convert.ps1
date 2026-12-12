# Converts one file with Microsoft Office through COM automation.
# Called by app/services/conversion/office.py with a timeout; never interactive.
#   -App     word | excel | powerpoint
#   -Source  input file (a private temporary copy)
#   -Target  output file
#   -Format  output format key (pdf, docx, txt, rtf, xlsx, xls, ods, pptx, ppt)
param(
  [Parameter(Mandatory = $true)][string]$App,
  [Parameter(Mandatory = $true)][string]$Source,
  [Parameter(Mandatory = $true)][string]$Target,
  [Parameter(Mandatory = $true)][string]$Format
)
$ErrorActionPreference = "Stop"
# msoAutomationSecurityForceDisable: macros in the converted file never run.
$NoMacros = 3

function Release($object) {
  if ($null -ne $object) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($object) }
}

switch ($App) {
  "word" {
    $codes = @{ pdf = 17; docx = 16; txt = 7; rtf = 6; doc = 0; odt = 23 }
    $word = New-Object -ComObject Word.Application
    try {
      $word.Visible = $false
      $word.DisplayAlerts = 0
      $word.AutomationSecurity = $NoMacros
      # Open(FileName, ConfirmConversions, ReadOnly, AddToRecentFiles, PasswordDocument, PasswordTemplate,
      #      Revert, WritePasswordDocument, WritePasswordTemplate, Format, Encoding, Visible, OpenAndRepair,
      #      DocumentDirection, NoEncodingDialog). A dummy password makes protected files fail instead of prompting.
      $doc = $word.Documents.Open($Source, $false, $true, $false, "-", "-", $false, "-", "-", 0, [Type]::Missing, $false, $false, 0, $true)
      try {
        if ($Format -eq "txt") {
          # SaveAs2(..., Encoding = 65001 UTF-8)
          $doc.SaveAs2($Target, 7, $false, "", $false, "", $false, $false, $false, $false, $false, 65001)
        } else {
          $doc.SaveAs2($Target, $codes[$Format])
        }
      } finally { $doc.Close(0); Release $doc }
    } finally {
      # Every document opened here is already closed without saving, so a plain Quit never prompts.
      if ($word.Documents.Count -eq 0) { $word.Quit() }
      Release $word
    }
  }
  "excel" {
    $codes = @{ xlsx = 51; xls = 56; ods = 60 }
    $excel = New-Object -ComObject Excel.Application
    try {
      $excel.Visible = $false
      $excel.DisplayAlerts = $false
      $excel.AskToUpdateLinks = $false
      $excel.AutomationSecurity = $NoMacros
      # Open(Filename, UpdateLinks, ReadOnly, Format, Password, WriteResPassword, IgnoreReadOnlyRecommended)
      $book = $excel.Workbooks.Open($Source, 0, $true, [Type]::Missing, "-", "-", $true)
      try {
        if ($Format -eq "pdf") { $book.ExportAsFixedFormat(0, $Target) }
        else { $book.SaveAs($Target, $codes[$Format]) }
      } finally { $book.Close($false); Release $book }
    } finally {
      if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
      Release $excel
    }
  }
  "powerpoint" {
    $codes = @{ pptx = 24; ppt = 1; pdf = 32; odp = 35 }
    # PowerPoint runs a single instance: if someone already has it open, this
    # attaches to it, so it is only quit when no other presentation is open.
    $powerpoint = New-Object -ComObject PowerPoint.Application
    try {
      $powerpoint.AutomationSecurity = $NoMacros
      $powerpoint.DisplayAlerts = 1  # ppAlertsNone
      # Open(FileName, ReadOnly, Untitled, WithWindow); "::-::" supplies a dummy password.
      $presentation = $powerpoint.Presentations.Open("$Source::-::", -1, 0, 0)
      try { $presentation.SaveAs($Target, $codes[$Format]) }
      finally { $presentation.Close(); Release $presentation }
    } finally {
      if ($powerpoint.Presentations.Count -eq 0) { $powerpoint.Quit() }
      Release $powerpoint
    }
  }
  default { throw "Unknown application: $App" }
}
