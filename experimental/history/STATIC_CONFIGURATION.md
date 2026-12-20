# Language Design Decision: Static Configuration and Feature Semantics

**Status:** Archived design. The backend is deferred and not implemented in v0.1.0.

This revision supersedes the previous component terminology. See [PROJECT.md](PROJECT.md#11-optional-lizp-static-configuration-backend) for the architecture and [TYPE_SYSTEM.md](TYPE_SYSTEM.md) for the shared type system.

## 1. Objectives

Lizp provides a typed, composable software configuration language for embedded systems. Static configuration is independent of BVM and runtime behavior programming.

- Lizp describes software features and their relationships.
- Native C implements and instantiates features.
- Configuration is elaborated and validated at build time.
- The backend generates C preprocessor macros, not C object instances.
- No runtime configuration parser, registry, VM, or additional allocation is required.
- Devicetree conventions are preserved where they improve familiarity without introducing unnecessary complexity.

## 2. Feature schemas and instances

`deffeature` defines a configuration schema; `feature` declares a configured instance. The `:compatible` property selects the schema.

```lisp
(deffeature sampling.sensor
  (period-ms u32 :default 1000)
  (buffer-size u32 :required t))

(feature indoor
  :compatible sampling.sensor
  :label indoor
  :period-ms 500
  :buffer-size 256)
```

Schemas use the shared Lizp type system described in `TYPE_SYSTEM.md`. Unknown properties, incompatible types, and missing required properties in the final configuration are errors.

The proposed property attributes are `:default`, `:required`, `:min`, `:max`, `:min-len`, `:max-len`, and `:description`. Detailed constraint semantics remain to be finalized.

## 3. Feature hierarchy

Typed features and untyped grouping features can contain children.

```lisp
(feature sensors
  (feature indoor
    :compatible sampling.sensor
    :label indoor
    :buffer-size 256)
  (feature outdoor
    :compatible sampling.sensor
    :label outdoor
    :buffer-size 1024))
```

Feature names are unique among siblings. Labels are globally unique. Grouping features do not imply native C objects.

## 4. Schema inheritance

Single inheritance through `:extends` is supported. A derived schema satisfies references expecting its parent schema, transitively.

```lisp
(deffeature network.interface
  (rx-buffer-size u32 :default 2048)
  (tx-buffer-size u32 :default 2048))

(deffeature network.ethernet
  :extends network.interface
  (device dt.node :required t)
  (mtu u16 :default 1500))

(deffeature network.cellular
  :extends network.interface
  (device dt.node :required t)
  (apn string :required t))
```

This is schema inheritance, not runtime object-oriented inheritance. Abstract schemas are not supported initially. Multiple inheritance and multiple compatibility declarations are deferred.

### Proposed inherited-property rules

| Modification | Proposed policy |
|---|---|
| Add properties | Allowed |
| Override defaults | Allowed |
| Change inherited property types | Prohibited |
| Remove inherited properties | Prohibited |
| Strengthen constraints | Allowed |
| Weaken constraints | Prohibited |
| Make an optional property required | Allowed |
| Make a required property optional | Prohibited |

These override rules remain proposals.

## 5. Composite features

Schemas may contain feature declarations, allowing reusable software subsystems. Schema properties are immutable compile-time lexical bindings available to internal declarations.

```lisp
(deffeature sampling.service
  (device dt.node :required t)
  (period-ms u32 :default 1000)
  (queue-size u32 :default 16)

  (feature queue
    :compatible messaging.queue
    :capacity queue-size)

  (feature timer
    :compatible kernel.timer
    :period-ms period-ms)

  (feature reader
    :compatible sampling.reader
    :device device
    :queue &self.queue
    :timer &self.timer))

(feature indoor
  :compatible sampling.service
  :label indoor
  :device &dt.label.temp0
  :period-ms 500)
```

Each composite instance elaborates its own configuration subtree. `&self.queue` resolves relative to the composite instance; it does not denote a runtime object.

Proposed rules: derived schemas inherit internal feature declarations, duplicate children must not silently merge, and recursive composition that cannot terminate is rejected. Precise nested `self` binding and inherited-child customization semantics remain open.

## 6. References and visibility

Canonical feature references use `&feat.label`. With `(use feat)`, the namespace may be omitted. Descendants can be addressed through hierarchical paths.

```lisp
(use feat)

;; Equivalent references
&feat.indoor.queue
&indoor.queue
```

All internal features are externally accessible. No public/private visibility mechanism is introduced. Accessibility does not guarantee stability across library versions; library authors may document stable child paths.

Typed references validate the target schema, including inherited compatibility.

```lisp
(deffeature mqtt.client
  (interfaces (array (ref network.interface)) :required t)
  (host string :required t)
  (port u16 :default 8883))
```

A feature reference retained as a final configuration property implies an initialization dependency on its target. References are not C pointers. References used only for compile-time property retrieval do not imply initialization dependencies.

## 7. Compile-time property access

The preferred syntax for cross-feature property retrieval is:

```lisp
(use feat)

(feature ethernet
  :compatible network.interface
  :label eth
  :rx-buffer-size 2048)

(feature storage
  :compatible memory.buffer
  :size (* (feat.prop &eth :rx-buffer-size) 2))
```

The resulting size is 4096. Property retrieval remains separate from hierarchical feature reference syntax. Its result type is determined by the target property schema.

The syntax is agreed; inclusion in the initial compiler implementation remains open. If implemented, the proposed semantics support forward dependencies, evaluate final effective property values, and reject circular property evaluation. General configuration graph queries such as `feat.count` and `feat.sum` remain deferred.

## 8. Overlays

External and nested overlays are supported.

```lisp
(use feat)

(feature indoor
  :compatible sampling.service
  :label indoor
  :device &dt.label.temp0
  :period-ms 500)

(overlay &indoor.timer
  :period-ms 250)
```

Equivalent nested form:

```lisp
(feature indoor
  :compatible sampling.service
  :label indoor
  :device &dt.label.temp0
  :period-ms 500

  (overlay &self.timer
    :period-ms 250))
```

Overlays explicitly customize an existing feature rather than implicitly merging duplicate declarations. The final configuration must satisfy its schemas.

### Proposed overlay rules

- Override existing properties or supply missing declared properties.
- Replace array values in their entirety.
- Preserve feature names, labels, and compatibility.
- Defer feature/property deletion and array append operations.
- Support overlays inside derived schemas for inherited children (not yet finalized).
- Apply multiple overlays in deterministic order. The last assignment wins (established).

### Proposed precedence

From lowest to highest priority:

1. Base schema defaults.
2. Derived schema defaults and overrides.
3. Feature instance properties.
4. Nested instance overlays.
5. External application overlays.

The last assignment wins. Explicit loading order within each layer and the exact placement of schema-level child overlays remain proposed.

Property expressions must, under the proposed evaluation model, observe final effective values. A parent property overlay therefore affects children that derive values from that property, unless the child property is explicitly overridden.

## 9. Feature status

Lizp retains the Devicetree-inspired `:status` property for developer familiarity, while replacing string values with a strongly typed enumeration.

The built-in enumeration is equivalent to:

```lisp
(defenum feat.status
  okay
  disabled)
```

Every feature has a built-in `status` property of type `feat.status`, defaulting to `feat.status.okay`.

```lisp
(feature indoor
  :compatible sampling.service
  :label indoor
  :device &dt.label.temp0
  :status feat.status.okay)
```

Short enumeration names are available through normal namespace exposure:

```lisp
(use feat)
(use feat.status)

(overlay &indoor
  :status disabled)
```

String values such as `"okay"` and `"disabled"` are not supported for status. The previously proposed built-in Boolean `:enabled` property is withdrawn. Schemas may independently declare application-specific Boolean `enabled` properties.

### Proposed hierarchical status semantics

A disabled parent effectively disables all descendants, regardless of their declared status. Disabled features remain in the configuration tree. References to disabled features require reconsideration under the newly adopted inferred initialization dependency model. A proposed rule is to reject an enabled feature that depends on a disabled feature, while allowing compile-time property reads.

```lisp
(use feat.status)

(feature sensors
  :status disabled
  (feature indoor
    :status okay))
```

| Feature | Declared status | Proposed effective status |
|---|---|---|
| sensors | disabled | disabled |
| sensors.indoor | okay | disabled |

Hierarchical status propagation, validation of disabled features, and references to disabled features still require final approval.

## 10. Configuration elaboration and C backend

The proposed compiler pipeline is:

1. Read source files and resolve imports.
2. Expand macros and evaluate independent compile-time constants.
3. Resolve schemas, types, and inheritance.
4. Construct feature identities and expand composite declarations.
5. Resolve overlays and effective property expressions.
6. Resolve references and validate the final configuration graph.
7. Generate a C preprocessor header.

The precise scheduling of property-dependent expressions and composite expansion must be defined before implementation. The normalized configuration graph is host-side only.

`LZ_FEATLABEL` is the preferred label lookup macro. Other C API names below remain illustrative:

```c
LZ_FEATLABEL(indoor)
LZ_PROP(node_id, period_ms)
LZ_FEAT_EXISTS(node_id)
LZ_FEAT_IS_OKAY(node_id)
LZ_FOREACH_STATUS_OKAY(compatible, fn)
```

The backend emits configuration macros only. Native software chooses storage, object definitions, initialization, and execution. No BVM dependency is introduced.

## 11. Conditional configuration

Compile-time conditional composition is supported. A disabled feature remains in the tree, whereas an unselected conditional declaration does not create a feature.

```lisp
(defconst use-cellular t)

(feature gateway
  (feature ethernet
    :compatible network.ethernet
    :device &dt.label.eth0)
  (when use-cellular
    (feature cellular
      :compatible network.cellular
      :device &dt.label.modem0
      :apn "example")))
```

Conditional composition is also supported inside composite schemas. The proposed initial condition inputs are compile-time constants, resolved enclosing schema properties, and read-only Kconfig or Devicetree values. Arbitrary cross-feature property queries in structural conditions are deferred pending evaluation-order design.

Exact supported control forms, bounded iteration, and structural overlay ordering remain open.

## 12. Inferred initialization dependencies

Final feature reference properties, including arrays of references, establish initialization dependencies automatically. No redundant `:depends-on` property is required initially.

```lisp
(use feat)

(feature cloud
  :compatible mqtt.client
  :interfaces '(&eth &lte)
  :host "broker.example.com")
```

Ethernet and LTE must be initialized before the MQTT client. Native C remains responsible for actual initialization; Lizp may emit dependency metadata as C macros. Compile-time-only property reads do not imply initialization dependencies.

Proposed: reject circular initialization dependencies, reject enabled features depending on effectively disabled features, and generate a deterministic topological order. Exceptions for references not requiring initialization and dependencies not expressed by references are deferred. Hierarchy alone is not proposed to imply initialization order.

## 13. Devicetree and Kconfig interoperability

Read-only interoperability is supported by design. Lizp may reference existing Devicetree nodes, retrieve their properties, and read resolved Kconfig values.

```lisp
(import dt)
(import kconfig)

(dt.prop &dt.label.uart0 :current-speed)
(kconfig.get CONFIG_NET_BUF_DATA_SIZE)
```

The exact API syntax, result typing, missing-property diagnostics, and build integration are proposed. Lizp does not initially generate or modify Devicetree or Kconfig. The compiler consumes resolved build configuration, not unresolved source fragments. The static backend remains independent of BVM.

## 14. Source files and inclusion

Static and runtime declarations may coexist in the same `.lizp` file. Separate directories and extensions are not required. The shared frontend routes declarations to the selected backend; static-only use must not require BVM.

Proposed source inclusion syntax:

```lisp
(import network)
(include "config/networking.lizp")
(include "config/telemetry.lizp")
```

`import` exposes library interfaces; `include` is intended to load application source. Include path resolution, namespace scope, duplicate inclusion, cycle detection and ordering remain open. Runtime declaration syntax remains open pending BVM assessment.

## 15. Feature-oriented terminology and modeling

The static configuration abstraction is called a **feature**: a named, configurable unit of software functionality or supporting resources. Primitive features and composite features use the same declaration model. A nested feature is called a **subfeature**; no separate `subfeature` keyword is proposed.

| Previous terminology | Current terminology |
|---|---|
| `defcomponent` | `deffeature` |
| `component` | `feature` |
| `comp` | `feat` |
| `comp.prop` | `feat.prop` |
| `comp.status` | `feat.status` |
| `&comp.indoor` | `&feat.indoor` |
| `LZ_COMPLABEL` | `LZ_FEATLABEL` |

Feature modeling and software product line engineering provide useful conceptual precedents. Existing typed properties, enumerations, conditional composition, inheritance and overlays can express optional features, alternatives and product variants without introducing dedicated feature-group syntax.

```lisp
(defenum telemetry.transport
  mqtt
  coap)

(deffeature telemetry.service
  (transport telemetry.transport :default telemetry.transport.mqtt)

  (cond
    ((= transport telemetry.transport.mqtt)
      (feature client :compatible mqtt.client))
    ((= transport telemetry.transport.coap)
      (feature client :compatible coap.client))))

(feature cloud
  :compatible telemetry.service
  :label cloud
  :transport telemetry.transport.coap)
```

The example assumes the referenced client schemas exist. Exact conditional declaration forms and their elaboration rules remain open as described above.

Product variants can be expressed through ordered configuration inclusion and overlays. Dedicated product-line constructs, automatic feature selection, SAT-based analysis and exhaustive feature-combination analysis are deferred. Compile-time assertions are a proposed way to express requires/excludes constraints that are not captured by typed references.

## 16. Feature predicates and aliases

Both the descriptive naming style and the conventional Lisp predicate style are supported. Aliases denote the same operation, not separate implementations or different semantics.

| Preferred name | Lisp-style alias | Meaning | Evaluation |
|---|---|---|---|
| `feat.exists` | `feat.exists-p` | Whether a feature exists in the elaborated configuration | Compile time |
| `feat.is-okay` | `feat.okay-p` | Whether a feature is effectively selected | Compile time |
| `feat.is-enabled` | `feat.enabled-p` | Whether a provisioned feature is enabled at runtime | Runtime design open |

All predicates return `bool`. The alias naming decision does not finalize the runtime mechanism. Both spellings resolve to the same canonical operation, with identical typing, diagnostics and execution semantics. No additional native operation or runtime storage is required merely to support an alias.

```lisp
(use feat)

(feat.exists &telemetry)
(feat.exists-p &telemetry)

(feat.is-okay &telemetry)
(feat.okay-p &telemetry)
```

The existence predicate must be able to test an absent feature without constructing an invalid ordinary reference. The exact special resolution rules for its argument remain open. Normal references continue to be non-nullable and must resolve to valid targets. The behavior of `feat.is-okay` on an absent target also remains open.

The meaning of effective selection depends on the final hierarchical status rules; those rules remain a proposal. General graph queries remain deferred.

## 17. Runtime feature toggles — architectural direction

Runtime feature toggling is a project objective, independent of static feature selection and service lifecycle management. A feature selected at build time may be disabled at runtime. A runtime toggle cannot create a native capability or resource that was not provisioned by the firmware.

| Concept | Meaning |
|---|---|
| Absent | No feature declaration in the final configuration |
| Static disabled | Feature exists but is not selected for the build |
| Static okay | Feature is selected for the build |
| Runtime enabled/disabled | Boolean decision controlling use of a provisioned capability |

The motivating use case is a traditional feature toggle queried by native C code:

```c
if (feature_enabled("telemetry")) {
    telemetry_publish(&data);
}
```

A generated identifier-based API could avoid runtime string lookup:

```c
/* Illustrative API, not finalized. */
if (LZ_FEAT_IS_ENABLED(LZ_FEATLABEL(telemetry))) {
    telemetry_publish(&data);
}
```

The native C implementation decides what enabling or disabling a feature means in practice. A toggle is not automatically a service start or stop command. Zephlets already provide service lifecycle operations; Lizp should not duplicate that abstraction or require a Zephlets dependency.

Potential Lizp runtime operations, not finalized:

```lisp
(feat.enable &telemetry)
(feat.disable &telemetry)
(feat.is-enabled &telemetry)
(feat.enabled-p &telemetry)
```

The terminology **enable/disable**, rather than start/stop, is established. The runtime API, representation (including a possible statically allocated bitmap), synchronization, initial toggle values, persistence, access permissions, dependency enforcement and update semantics remain open.

BVM may eventually evaluate or modify feature toggle decisions, potentially using OTA-replaceable logic. Its exact role remains open until the VM is assessed. Native feature toggles should be considered independently of BVM; static configuration requires neither a toggle registry nor a VM. Optional runtime toggle infrastructure is separate from the macro-only static backend.

## 18. Decision summary

| Aspect | Decision |
|---|---|
| Schema declaration | `deffeature` |
| Instance declaration | `feature` |
| Schema selection | `:compatible` |
| Single schema inheritance | `:extends` |
| Derived schema reference compatibility | Supported |
| Abstract schemas | Not supported initially |
| Composite schemas | Supported |
| Composite property scope | Immutable compile-time lexical bindings |
| Relative references | `&self.child` |
| External child access | Unrestricted hierarchical references |
| Explicit encapsulation | Not required |
| Cross-feature property access | `feat.prop` syntax agreed; initial implementation open |
| External overlays | Supported |
| Nested overlays | Supported |
| Feature activation | `:status` |
| Status type | `feat.status` |
| Status members | `okay`, `disabled` |
| Default status | `okay` |
| Built-in Boolean `:enabled` | Withdrawn |
| Overlay conflicts | Last assignment wins |
| Conditional composition | Supported |
| Initialization dependencies | Inferred from final feature reference properties |
| Explicit dependency property | Not required initially |
| DT and Kconfig integration | Read-only property/value access |
| Feature label macro | `LZ_FEATLABEL` |
| Mixed static/runtime source | Supported |
| Source inclusion | `include` proposed |
| Generated target output | C preprocessor macros |
| Native instantiation | Native C responsibility |
| Runtime infrastructure | None required |
| BVM dependency | None for static configuration |
| Subfeatures | Nested features; no separate keyword |
| Feature predicates | Descriptive and Lisp-style aliases |
| Existence | `feat.exists`, `feat.exists-p` |
| Static selection | `feat.is-okay`, `feat.okay-p` |
| Runtime enablement naming | `feat.is-enabled`, `feat.enabled-p` |
| Runtime toggle terminology | Enable/disable, not start/stop |
| Runtime toggle mechanism | Open |
| BVM toggle integration | Open pending VM assessment |
| Service lifecycle | Native implementation / Zephlets; not duplicated by Lizp |

## 19. Remaining design questions

- Final inherited-property override and constraint rules.
- Inheritance and customization of internal feature declarations.
- Precise nested `self` scope and recursive composition validation.
- Initial availability and dependency evaluation semantics of `feat.prop`.
- Overlay precedence layers, ordering, permitted modifications, and structural conditional evaluation.
- Effective hierarchical status and validation of disabled features.
- Devicetree and Kconfig interoperability details.
- Final generated C macro API, identifier encoding, and iteration order.
- Build-system integration and compiler diagnostics.
- Initialization dependency cycles, disabled targets, exceptions and generated ordering macros.
- Conditional control forms, iteration bounds, and references to absent features.
- Include semantics and mixed-source backend selection.
- Predicate resolution for absent features and final effective-status semantics.
- Optional runtime toggle representation, API, synchronization and persistence.
- BVM integration with native feature toggles and OTA policy deployment.
- Feature constraints and potential host-side product-line analysis.

Runtime behavior abstractions, contracts, event handling, and instantiation remain open pending BVM assessment and are outside this document.

**Compose features at build time. Implement functionality in C. Keep dynamic toggle policies open for BVM assessment.**
