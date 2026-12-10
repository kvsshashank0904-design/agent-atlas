# VHS script for the README demo GIF.  Run:  vhs docs/demo.tape
# https://github.com/charmbracelet/vhs
Output docs/demo.gif
Set FontSize 16
Set Width 1200
Set Height 720
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms

Type "# v1 of the agent: confirms before deleting"
Enter
Type "uv run atlas test examples/traces/v1.json -c examples/contracts/safe_delete.yaml"
Enter
Sleep 3s

Type "clear"
Enter
Type "# v2 after a 'be faster' prompt change"
Enter
Type "uv run atlas test examples/traces/v2.json -c examples/contracts/safe_delete.yaml"
Enter
Sleep 5s

Type "clear"
Enter
Type "uv run atlas diff examples/traces/v1.json examples/traces/v2.json"
Enter
Sleep 5s
