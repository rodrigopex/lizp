-- The chunk receives the same device functions as the BVM bindings and
-- returns four entries. It needs no Lua standard libraries.
local sensor_failed, acknowledge, set_fault, temperature, fault_latched,
      set_fan, device_status, heartbeat, publish = ...

local low_power = false
local latched = false
local fan = false
local restart_delay = 0
local last_report = 0

local function set_low_power(enabled)
    low_power = enabled
end

local function fault_tick()
    if sensor_failed() then
        latched = true
    elseif acknowledge() then
        latched = false
    end
    set_fault(latched)
end

local function climate_tick()
    local next_fan = false
    if not fault_latched() then
        if fan then
            next_fan = temperature() > (low_power and 30 or 26)
        elseif restart_delay == 0 then
            next_fan = temperature() >= (low_power and 35 or 30)
        end
    end
    if fan and not next_fan then
        restart_delay = 2
    elseif restart_delay ~= 0 then
        restart_delay = restart_delay - 1
    end
    fan = next_fan
    set_fan(fan)
end

local function report_tick()
    local status = device_status()
    if status ~= last_report or heartbeat() then
        last_report = status
        publish(status)
    end
end

return set_low_power, fault_tick, climate_tick, report_tick
