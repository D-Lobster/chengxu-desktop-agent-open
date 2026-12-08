on run argv
    if (count of argv) < 1 then return "deny"
    set promptText to item 1 of argv
    try
        set dialogResult to display dialog promptText with title "承序 · 本机操作授权" buttons {"拒绝", "仅本次允许", "本次会话授权"} default button "拒绝" cancel button "拒绝" with icon caution giving up after 30
        if gave up of dialogResult then return "deny"
        set selectedButton to button returned of dialogResult
        if selectedButton is "本次会话授权" then return "all"
        if selectedButton is "仅本次允许" then return "once"
        return "deny"
    on error errMsg number errNum
        return "deny"
    end try
end run
