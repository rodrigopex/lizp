local debounce = dofile(arg[1])
local samples = io.read("a")
assert(not samples:find("[^01\n]"))
for level in samples:gmatch("[01]") do
    io.write(debounce(tonumber(level)))
end
io.write("\n")
