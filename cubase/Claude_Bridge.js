// Claude Bridge - MIDI Remote script that exposes Cubase to an external
// process as a small JSON-RPC service carried over SysEx.
//
// ES5 only (Cubase runs scripts in an ES5 sandbox).
//
// Wire format, both directions, one SysEx message per chunk:
//   F0 7D 43 42 <id> <chunkIndex> <isLast> <payload: 7-bit ASCII JSON> F7
// Requests are JSON objects with an "op" field, replies echo the request id.

var midiremote_api = require('midiremote_api_v1')

var BRIDGE_VERSION = '0.2.0'
var HEADER = [0xf0, 0x7d, 0x43, 0x42]
var DEFAULT_CHUNK = 200

var driver = midiremote_api.makeDeviceDriver('Claude', 'Bridge', 'daw-ai-control')
var midiIn = driver.mPorts.makeMidiInput('fromClaude')
var midiOut = driver.mPorts.makeMidiOutput('toClaude')

driver.makeDetectionUnit().detectPortPair(midiIn, midiOut)
    .expectInputNameStartsWith('ClaudeToCubase')
    .expectOutputNameStartsWith('CubaseToClaude')

//-----------------------------------------------------------------------------
// Surface: one placeholder so the device has a visible layout.
//-----------------------------------------------------------------------------
var surface = driver.mSurface
surface.makeBlindPanel(0, 0, 4, 2)
var placeholder = surface.makeButton(0, 2, 4, 1)
placeholder.mSurfaceValue.mMidiBinding.setInputPort(midiIn).bindToControlChange(15, 119)

//-----------------------------------------------------------------------------
// Page, command table and DirectAccess roots
//-----------------------------------------------------------------------------
var page = driver.mMapping.makePage('Bridge')
var host = page.mHostAccess

// Commands must be declared at load time. The installer replaces the next
// line with every command from the user's Key Commands.xml.
var COMMANDS = [['Transport', 'Start'], ['Transport', 'Stop']] // @COMMANDS@
var commandIndex = {}
var commandVars = []
var commandBindings = []
var loadErrors = []

for (var ci = 0; ci < COMMANDS.length; ++ci) {
    try {
        var cv = surface.makeCustomValueVariable('cmd' + ci)
        commandVars.push(cv)
        commandBindings.push(page.makeCommandBinding(cv, COMMANDS[ci][0], COMMANDS[ci][1]))
        commandIndex[COMMANDS[ci][0] + '\n' + COMMANDS[ci][1]] = ci
    } catch (e) {
        commandVars.push(null)
        commandBindings.push(null)
        loadErrors.push('cmd ' + ci + ': ' + e)
    }
}

var roots = {}
function addRoot(name, hostObject) {
    try {
        if (!host.makeDirectAccess) {
            loadErrors.push('makeDirectAccess missing')
            return
        }
        roots[name] = host.makeDirectAccess(hostObject)
    } catch (e) {
        loadErrors.push('root ' + name + ': ' + e)
    }
}
addRoot('mix', host.mMixConsole)
addRoot('sel', host.mTrackSelection.mMixerChannel)
addRoot('transport', host.mTransport)

//-----------------------------------------------------------------------------
// Runtime state
//-----------------------------------------------------------------------------
var queue = []
var partial = {}
var savedMapping = null
var pageIdleCount = 0
var driverIdleCount = 0

function toAscii(text) {
    return text.replace(/[\u0080-￿]/g, function (c) {
        var hex = c.charCodeAt(0).toString(16)
        while (hex.length < 4) hex = '0' + hex
        return '\\u' + hex
    })
}

function send(activeDevice, id, obj, chunkSize) {
    var text = toAscii(JSON.stringify(obj))
    var size = chunkSize > 0 ? chunkSize : DEFAULT_CHUNK
    var total = Math.max(1, Math.ceil(text.length / size))
    for (var c = 0; c < total; ++c) {
        var msg = HEADER.concat([id & 0x7f, c & 0x7f, c === total - 1 ? 1 : 0])
        var end = Math.min(text.length, (c + 1) * size)
        for (var k = c * size; k < end; ++k) msg.push(text.charCodeAt(k) & 0x7f)
        msg.push(0xf7)
        midiOut.sendMidi(activeDevice, msg)
    }
}

//-----------------------------------------------------------------------------
// Operations
//-----------------------------------------------------------------------------
function call(obj, name, args) {
    if (!obj[name]) return undefined
    try {
        return obj[name].apply(obj, args)
    } catch (e) {
        return '!' + e
    }
}

function describeNode(da, m, id) {
    return {
        id: id,
        title: call(da, 'getObjectTitle', [m, id]),
        type: call(da, 'getObjectTypeName', [m, id]),
        name: call(da, 'getObjectUniqueName', [m, id]),
        children: call(da, 'getNumberOfChildObjects', [m, id]),
        params: call(da, 'getNumberOfParameters', [m, id])
    }
}

function readTags(da, m, id, tags) {
    var out = {}
    var total = da.getNumberOfParameters(m, id)
    for (var i = 0; i < total; ++i) {
        var tag = da.getParameterTagByIndex(m, id, i)
        if (tags.indexOf(tag) >= 0) out[tag] = call(da, 'getParameterDisplayValue', [m, id, tag])
    }
    return out
}

function walk(da, m, id, depth, budget, tags) {
    var node = describeNode(da, m, id)
    if (tags) node.p = readTags(da, m, id, tags)
    budget.left -= 1
    if (depth > 0 && typeof node.children === 'number' && node.children > 0) {
        node.kids = []
        var ids = childIds(da, m, id)
        for (var i = 0; i < ids.length && budget.left > 0; ++i) {
            node.kids.push(walk(da, m, ids[i], depth - 1, budget, tags))
        }
    }
    return node
}

function isChannel(da, m, id) {
    var type = call(da, 'getObjectTypeName', [m, id])
    return typeof type === 'string' && type.length > 7 && type.indexOf('Channel') === type.length - 7
}

// Child ids without repeats. After channels are added, Cubase can report the
// right number of mixer channels but repeat the last one in place of another
// (seen on 16.0.5: an input channel vanished from the list). Channels lost that
// way still answer by id, so they are found by scanning the id range.
var SCAN_PAST = 1000
function childIds(da, m, parent) {
    var count = da.getNumberOfChildObjects(m, parent)
    var ids = []
    var seen = {}
    var highest = parent
    for (var i = 0; i < count; ++i) {
        var id = da.getChildObjectID(m, parent, i)
        if (seen[id]) continue
        seen[id] = true
        ids.push(id)
        if (id > highest) highest = id
    }
    if (ids.length < count && parent === da.getBaseObjectID(m)) {
        for (var probe = parent + 1; probe <= highest + SCAN_PAST && ids.length < count; ++probe) {
            if (!seen[probe] && isChannel(da, m, probe)) ids.push(probe)
        }
    }
    return ids
}

// One compact row per mixer channel, with pan read from the channel's panner.
function listChannels(da, m, tags) {
    var ids = childIds(da, m, da.getBaseObjectID(m))
    var rows = []
    for (var i = 0; i < ids.length; ++i) {
        var id = ids[i]
        var row = {
            id: id,
            title: call(da, 'getObjectTitle', [m, id]),
            type: call(da, 'getObjectTypeName', [m, id]),
            p: readTags(da, m, id, tags)
        }
        var kids = da.getNumberOfChildObjects(m, id)
        for (var k = 0; k < kids; ++k) {
            var kid = da.getChildObjectID(m, id, k)
            if (call(da, 'getObjectTypeName', [m, kid]) === 'Panner') {
                row.panner = kid
                row.pan = call(da, 'getParameterDisplayValue', [m, kid, 4201])
                break
            }
        }
        rows.push(row)
    }
    return rows
}

function findPlugins(da, m, slotId, req) {
    var pm = da.mPluginManager
    if (!pm) throw 'plugin manager not available in this host'
    var total = pm.getNumberOfPluginCollections(m, slotId)
    var index = typeof req.collection === 'number' ? req.collection : pm.getIndexOfActivePluginCollection(m, slotId)
    if (index < 0) index = pm.getIndexOfDefaultPluginCollection(m, slotId)
    var collection = pm.getPluginCollectionByIndex(m, slotId, index)
    var needle = (req.q || '').toLowerCase()
    var limit = req.count || 25
    var matches = []
    var matched = 0
    for (var i = 0; i < collection.mEntries.length; ++i) {
        var e = collection.mEntries[i]
        var hay = (e.mPluginName + ' ' + e.mPluginVendor + ' ' + e.mSubCategories).toLowerCase()
        if (needle && hay.indexOf(needle) < 0) continue
        matched += 1
        if (matches.length < limit) {
            matches.push({ name: e.mPluginName, vendor: e.mPluginVendor, category: e.mSubCategories, uid: e.mPluginUID })
        }
    }
    return { collections: total, collection: collection.mName, available: collection.mEntries.length, matched: matched, plugins: matches }
}

function listParams(da, m, id, from, count) {
    var total = da.getNumberOfParameters(m, id)
    var out = []
    for (var i = from; i < total && i < from + count; ++i) {
        var tag = da.getParameterTagByIndex(m, id, i)
        out.push({
            tag: tag,
            title: call(da, 'getParameterTitle', [m, id, tag, 40]),
            display: call(da, 'getParameterDisplayValue', [m, id, tag]),
            units: call(da, 'getParameterDisplayUnits', [m, id, tag]),
            value: call(da, 'getParameterProcessValue', [m, id, tag])
        })
    }
    return { total: total, from: from, params: out }
}

function handle(activeDevice, m, req) {
    var op = req.op
    if (op === 'ping') {
        var rootInfo = {}
        for (var name in roots) {
            rootInfo[name] = m ? call(roots[name], 'getBaseObjectID', [m]) : null
        }
        var appVersion = null
        try {
            appVersion = midiremote_api.mDefaults.mAppVersion.getVersionString()
        } catch (e) {}
        return {
            bridge: BRIDGE_VERSION,
            app: call(midiremote_api.mDefaults, 'getAppName', []),
            appVersion: appVersion,
            hasMapping: !!m,
            roots: rootInfo,
            pageIdle: pageIdleCount,
            driverIdle: driverIdleCount,
            commands: COMMANDS.length,
            loadErrors: loadErrors
        }
    }
    if (op === 'echo') {
        var filler = ''
        for (var n = 0; n < (req.n || 0); ++n) filler += 'x'
        return { got: (req.pad || '').length, filler: filler }
    }
    if (!m) throw 'no active mapping yet'
    if (op === 'cmds') {
        var first = req.from || 0
        return { total: COMMANDS.length, from: first, commands: COMMANDS.slice(first, first + (req.count || 200)) }
    }
    if (op === 'cmd') {
        var ci = commandIndex[req.category + '\n' + req.name]
        var v = commandVars[ci]
        if (!v) throw 'unknown command ' + req.category + ' / ' + req.name
        var can = call(commandBindings[ci], 'canPerform', [m])
        if (can === false && !req.force) return { triggered: false, canPerform: false }
        v.setProcessValue(activeDevice, 1)
        v.setProcessValue(activeDevice, 0)
        return { triggered: true, canPerform: can }
    }
    var da = roots[req.root || 'mix']
    if (!da) throw 'unknown root ' + req.root
    var id = typeof req.id === 'number' ? req.id : da.getBaseObjectID(m)
    if (op === 'node') return describeNode(da, m, id)
    if (op === 'tree') return walk(da, m, id, req.depth || 1, { left: req.max || 300 }, req.tags)
    if (op === 'channels') return listChannels(da, m, req.tags || [])
    if (op === 'plugins') return findPlugins(da, m, id, req)
    if (op === 'setplugin') {
        if (req.uid) return { ok: da.mPluginManager.trySetSlotPlugin(m, id, req.uid, !!req.discard) }
        da.mPluginManager.resetSlotPlugin(m, id)
        return { ok: true }
    }
    if (op === 'params') return listParams(da, m, id, req.from || 0, req.count || 20)
    if (op === 'set') {
        if (typeof req.display === 'string') da.setParameterDisplayValue(m, id, req.tag, req.display)
        else da.setParameterProcessValue(m, id, req.tag, req.value)
        return {
            display: call(da, 'getParameterDisplayValue', [m, id, req.tag]),
            value: call(da, 'getParameterProcessValue', [m, id, req.tag])
        }
    }
    throw 'unknown op ' + op
}

function run(activeDevice, m, req) {
    var reply
    try {
        reply = { ok: true, result: handle(activeDevice, m, req) }
    } catch (e) {
        reply = { ok: false, error: '' + e }
    }
    send(activeDevice, req._id, reply, req.chunk)
}

function drain(activeDevice, m) {
    while (queue.length > 0) run(activeDevice, m, queue.shift())
}

//-----------------------------------------------------------------------------
// Callbacks
//-----------------------------------------------------------------------------
midiIn.mOnSysex = function (activeDevice, message) {
    if (message.length < 8) return
    for (var h = 0; h < HEADER.length; ++h) {
        if (message[h] !== HEADER[h]) return
    }
    var id = message[4]
    var text = ''
    for (var i = 7; i < message.length - 1; ++i) text += String.fromCharCode(message[i])
    partial[id] = (message[5] === 0 ? '' : partial[id] || '') + text
    if (message[6] !== 1) return
    var body = partial[id]
    delete partial[id]
    var req
    try {
        req = JSON.parse(body)
    } catch (e) {
        send(activeDevice, id, { ok: false, error: 'bad json: ' + e }, 0)
        return
    }
    req._id = id
    // Run right away with the mapping saved at page activation (about 15 ms).
    // Before the page is active, wait for the next idle tick instead.
    if (savedMapping && !req.idle) run(activeDevice, savedMapping, req)
    else queue.push(req)
}

page.mOnActivate = function (activeDevice, activeMapping) {
    savedMapping = activeMapping
    for (var name in roots) {
        try {
            roots[name].activate(activeMapping)
        } catch (e) {
            loadErrors.push('activate ' + name + ': ' + e)
        }
    }
}

page.mOnDeactivate = function (activeDevice, activeMapping) {
    for (var name in roots) {
        try {
            roots[name].deactivate(activeMapping)
        } catch (e) {}
    }
    savedMapping = null
}

page.mOnIdle = function (activeDevice, activeMapping) {
    pageIdleCount += 1
    savedMapping = activeMapping
    drain(activeDevice, activeMapping)
}

driver.mOnIdle = function (activeDevice) {
    driverIdleCount += 1
    // Fallback when the page idle callback is not delivered by this host.
    if (pageIdleCount === 0 && queue.length > 0) drain(activeDevice, savedMapping)
}
