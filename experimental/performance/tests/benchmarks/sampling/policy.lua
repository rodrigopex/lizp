local set_period, set_threshold, start = ...

local function configure(threshold)
    local status = set_period(1000)
    if status ~= 0 then return status end
    status = set_threshold(threshold)
    if status ~= 0 then return status end
    return start()
end

return function() return configure(101) end,
       function() return configure(35) end,
       function() return set_period(10000) end,
       function() return set_period(1000) end
