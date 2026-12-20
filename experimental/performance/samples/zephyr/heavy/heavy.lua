-- Matched port of the resumable Lizp workload, not Lua Zephyr's upstream script.
local publish, even = ...
local job, cursor, score, weighted_sum, letter, letter_sum = 0, 0, 0, 0, 0, 0
local paused, reducing = false, false

local function clear_job()
    cursor, score, weighted_sum, letter, letter_sum = 0, 0, 0, 0, 0
    reducing = false
end

local function tick()
    if paused or job >= 10 then return end
    if not reducing then
        for _ = 1, 10 do
            cursor = cursor + 1
            score = score + (cursor * cursor - cursor)
            letter = letter == 25 and 0 or letter + 1
            letter_sum = letter_sum + (65 + letter)
        end
        if cursor == 50 then
            score = score + (56 + job)
            cursor = 0
            reducing = true
        end
    else
        for _ = 1, 10 do
            cursor = cursor + 1
            local value = cursor * score
            if even(value) then
                weighted_sum = weighted_sum + value
            else
                weighted_sum = weighted_sum - value
            end
        end
        if cursor == 200 then
            publish(job, score + weighted_sum + 50, letter_sum)
            job = job + 1
            clear_job()
        end
    end
end

return tick,
       function() paused = true end,
       function() paused = false end,
       function()
           job = 0
           paused = false
           clear_job()
       end
