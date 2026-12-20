local stable, different = 0, 0

return function(level)
    if level == stable then
        different = 0
    else
        different = different + 1
        if different == 3 then
            stable, different = level, 0
        end
    end
    return stable
end
