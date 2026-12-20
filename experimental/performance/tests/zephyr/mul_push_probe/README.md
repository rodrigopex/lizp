# Phase 1C: mixed slot/stack multiplication

`MUL_PUSH_I32 lhs rhs` (`0x0b`, two little-endian `u16` slot ordinals)
is an experimental instruction in private package/ISA pair `(131, 131)`.
It reads two checked `i32` slots, pushes one checked product, and charges
three fuel units, exactly like `LOAD lhs; LOAD rhs; MUL_I32`. It does not
write a slot or expose pointers. Overflow retains the existing controlled
fault and does not push a result. Existing production and earlier private
pairs do not admit this opcode.

The hand-authored comparison keeps the same executor and entry IDs.
Each invocation computes 32 products from runtime data cells. One entry
stores each product; another puts the product above a sentinel argument
and passes both through the unchanged native frame. The firmware checks
the stored product, native argument order, and exact call counts.
Independent host vectors check signed boundaries, overflow before
publication or native effects, slot types/range, truncated operands, stack
claims, fuel, and earlier-version rejection.

## Run the board screen

Use the [pinned nRF52833 DK workspace](../timing_probe/README.md) and
export `PYENV_VERSION=zephyr`. From the workspace, set `bvm_root` to the
BVM worktree:

```sh
app="$bvm_root/tests/zephyr/mul_push_probe"
build="$bvm_root/build/mul-push-probe"
west build -b nrf52833dk/nrf52833 -d "$build/stack" "$app"
west build -b nrf52833dk/nrf52833 -d "$build/mixed" "$app" -- -DMUL_PUSH_MIXED=ON
python3 -B "$app/screen.py" "$build" "$bvm_root/build/mul-push-screen" \
  --workspace "$PWD" --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL
```

The screen uses three boots per image and nine batches per case per
boot. Each batch calls the same entry 128 times. A reported cycle range
per product includes surrounding operations and the amortized invocation
cost, not isolated multiply cost or p99.

## Isolated screen results

On the nRF52833 DK with the pinned GCC configuration, all six boots
passed. The flash, reset and capture workflow took **11.06 seconds**.

| Context | Stack sequence, min–max cycles per product | Mixed opcode, min–max cycles per product |
|---|---:|---:|
| Store the product | 283.11–295.21 | 174.88–200.61 |
| Pass it through the native frame | 584.77–587.99 | 474.39–477.79 |

The mixed fixture used 832 B of serialized package instead of 960 B,
1,482 B of verifier scratch instead of 2,156 B, and two operand cells
instead of three. The entry fuel claims remained 129 (store) and 161
(native). The firmware images used 29,100/28,972 B flash and
7,872/7,168 B static RAM, respectively. These differences compare two
packages on the same experimental executor; they are not the cost of
adding the handler to a production image.

## Matched heavy-workload screen

The follow-on benchmark keeps the heavy source, checksums, and publication
schedule unchanged. It selects only adjacent `LOAD; LOAD; MUL_I32`
already present in the typed experimental fixture. It does not cross a
label, select arbitrary native bindings, or change normal Lizp lowering.
Both builds use the same experimental executor and private pair.

Use the [heavy benchmark workspace](../../../samples/zephyr/heavy/README.md).
With `$app` set to `samples/zephyr/heavy` in the BVM worktree, build
the same pruned release of the benchmark twice with these settings:

```sh
hybrid="$bvm_root/build/heavy-hybrid"
for mode in stack mixed; do
  select=OFF
  if [ "$mode" = mixed ]; then select=ON; fi
  west build -b nrf52833dk/nrf52833 -d "$hybrid/$mode" "$app" -- \
    -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON \
    -DHEAVY_INC_OPCODE=ON -DHEAVY_TRIM_RELOADS=ON -DHEAVY_PRUNE_PRIVATE_SLOTS=ON \
    -DHEAVY_HYBRID_PROFILE=ON "-DHEAVY_MUL_PUSH_OPCODE=$select"
done
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$bvm_root/build/heavy-dwt" "$bvm_root/build/heavy-hybrid-screen" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --hybrid-pair "$hybrid/stack" "$hybrid/mixed" \
  --screen --variants verified-hybrid-stack verified-hybrid-mixed lua
```

All nine boots and 18 golden-checked passes completed in **16.52 seconds**,
including flashes and resets.

| Mode | First-use cycles, min–max | Steady cycles, min–max | Flash | Static RAM |
|---|---:|---:|---:|---:|
| Verified stack control | 4,828,555–4,828,610 | 4,471,024–4,471,073 | 31,184 B | 13,952 B |
| Verified with `MUL_PUSH_I32` | 4,520,557–4,521,361 | 4,183,613–4,184,592 | 31,144 B | 13,568 B |
| Lua 5.5.0 | 3,076,806–3,076,818 | 2,999,258–2,999,267 | 74,460 B | 17,440 B |

The observed steady cycle range fell about **6.4%** against the same-executor
stack control. Fusing 20 sites removed 40 encoded instructions and 40
package bytes; reserved verifier scratch decreased by 360 B. The heavy
default fuel remained 311, with the same 18 data cells, three operand
cells and five native bindings. The mixed screen was still slower than
Lua. This is not p99 or a claim about the wider suite.

Keep this as evidence for one mixed form. Before production selection,
compare the full p99 and footprint against both the earlier pruned
executor and a same-executor control. That separates the cost of adding
the handler from the gain from selecting it. Do not infer a broad
hybrid ISA win from this workload.

## Heavy p99 confirmation

Keep the earlier verified `build/heavy-prune` image from the
[private-slot run](../add_probe/README.md#private-slot-board-results).
Do not rebuild it with the new executor. Its package and the new stack
control differ only in the two private version bytes. The four images
must match the hashes recorded by the prior private-slot and hybrid
screen runs before using the result to isolate the executor change.
With the paths from the previous steps:

```sh
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$bvm_root/build/heavy-dwt" "$bvm_root/build/heavy-hybrid-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-inc-build "$bvm_root/build/heavy-inc/inc" \
  --verified-trim-build "$bvm_root/build/heavy-trim" \
  --verified-prune-build "$bvm_root/build/heavy-prune" \
  --hybrid-pair "$hybrid/stack" "$hybrid/mixed" \
  --variants verified-prune verified-hybrid-stack verified-hybrid-mixed lua \
  --rounds 4 --boots-per-round 25
```

Compare new stack to earlier pruned to measure enabling the
hybrid-capable executor; compare mixed to new stack to measure selecting
the mixed opcode. Compare mixed to earlier pruned for the net change.
The Lua row gives the cross-runtime ratio for this workload, not a
holdout or general claim.

### Confirmed heavy p99

Four rounds of 25 boots per image passed **400 boots and 800 checked
passes** on the pinned nRF52833 DK. The three BVM modes are experimental
target-verified builds. The earlier pruned and hybrid stack packages have
identical descriptors and code; only the version bytes differ.

| Mode | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| Earlier pruned executor | 4,667,777 | 4,320,612 | 30,944 B | 13,952 B |
| Hybrid-capable executor, same stack code | 4,828,626 | 4,471,126 | 31,184 B | 13,952 B |
| Hybrid-capable executor, `MUL_PUSH_I32` | 4,522,109 | 4,185,125 | 31,144 B | 13,568 B |
| Lua 5.5.0 | 3,076,825 | 2,999,273 | 74,460 B | 17,440 B |

The hybrid-capable build was **3.48% slower** on the unchanged stack
sequence than the earlier executor. Selecting `MUL_PUSH_I32` then lowered
steady p99 by **6.40%** on that executor. The **net improvement was 3.14%**
(67.51 to 65.39 ms), with 200 B more flash, 384 B less static RAM and no
change in the observed BVM stack watermarks. Lua measured 46.86 ms;
the mixed build still needs a further 2.79× speedup to reach half that
latency on this workload.

Retain the private experiment but do not expand the slot opcode family
on this evidence. A same-executor comparison alone would have overstated
the benefit of adopting it. The controller and real holdouts were not
timed with this profile.
