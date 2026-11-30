Remove-Item .\project_dump.txt -ErrorAction SilentlyContinue
$exts = @(".py",".js",".jsx",".ts",".tsx",".json",".yml",".yaml",".toml",".md",".txt",".html",".css",".env.example")
$skip = "\\(node_modules|\.git|__pycache__|venv|\.venv|dist|build|\.next)\\"
Get-ChildItem -Recurse -File | Where-Object {
  ($_.FullName -notmatch $skip) -and ($exts -contains $_.Extension.ToLower()) -and ($_.Name -ne "project_dump.txt")
} | ForEach-Object {
  "=== FILE: $($_.FullName) ===" | Add-Content .\project_dump.txt
  Get-Content $_.FullName -Raw | Add-Content .\project_dump.txt
  "`n`n" | Add-Content .\project_dump.txt
}
cmd /c "tree /f /a" > .\folder_tree.txt
