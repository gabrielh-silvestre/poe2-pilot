-- pob-mcp Lua bridge
--
-- Drives Path of Building headlessly over a newline-delimited JSON-RPC
-- protocol on stdin/stdout, so the pob-mcp Python MCP server can load,
-- inspect, and mutate a build using PoB's own calculation engine.
--
-- Run as:  luajit <this-file's-absolute-path>  (with CWD set to <pob-install>/src)
--
-- Forked from src/HeadlessWrapper.lua (MIT-licensed, see LICENSE.md in the
-- PathOfBuilding-PoE2 repo) rather than depending on it, since release
-- installs exclude that file (manifest.cfg's [program] exclude-files).
-- Differences from the original:
--   * stdout is reserved for JSON-RPC frames; ConPrintf/print go to stderr.
--   * Deflate/Inflate are real (LuaJIT FFI + zlib, raw deflate/wbits=-15)
--     instead of no-op stubs -- Timeless Jewel data and build import/export
--     codes both depend on them.
--   * continuousIntegrationMode is left off, so ModCache.lua loads normally
--     (the original skips it for mod-parsing test isolation).
--   * Adds the JSON-RPC request loop and RPC method table at the bottom.

-- Resolve our own directory so we can dofile() our sibling json.lua
-- regardless of the process's current working directory (which must be
-- <pob-install>/src for Launch.lua's own relative dofile()s to resolve).
local scriptPath = (arg and arg[0]) or "pob_bridge.lua"
local scriptDir = scriptPath:match("^(.*)[/\\][^/\\]*$") or "."
local json = dofile(scriptDir .. "/json.lua")

-- ===========================================================================
-- Protocol-safe output: keep stdout exclusively for JSON-RPC frames.
-- ===========================================================================

local function stderrPrint(...)
	local n = select("#", ...)
	local parts = {}
	for i = 1, n do
		parts[i] = tostring((select(i, ...)))
	end
	io.stderr:write(table.concat(parts, "\t"), "\n")
end
_G.print = stderrPrint

-- PoB2 0.24+ ships the full host API (SimpleGraphic) as headless stubs in
-- _SimpleGraphic.def.lua: load it first so any host function newer PoB code calls
-- exists; every definition below (callbacks, real Deflate/Inflate, module
-- loading, stderr printing) then overrides its stub.
do
	local defs = io.open("_SimpleGraphic.def.lua", "r")
	if defs then
		defs:close()
		dofile("_SimpleGraphic.def.lua")
		_G.print = stderrPrint
	end
end

-- PoB2 0.25 constructs objects in two steps, new("Item"):Item(raw), and refuses
-- arguments to new(); older versions took them in new("Item", raw) directly.
function construct(className, ...)
	-- Old syntax first: on 0.25 it fails at once ("Extra argument passed to new()"),
	-- before any constructor runs; calling new(className) bare on an older version
	-- would run its constructor without arguments.
	local ok, object = pcall(new, className, ...)
	if ok then
		return object
	end
	if not tostring(object):find("Extra argument", 1, true) then
		error(object, 0)
	end
	object = new(className)
	return object[className](object, ...)
end

local function writeFrame(obj)
	io.stdout:write(json.encode(obj), "\n")
	io.stdout:flush()
end

-- ===========================================================================
-- Callbacks (identical to HeadlessWrapper.lua)
-- ===========================================================================

local callbackTable = { }
local mainObject
function runCallback(name, ...)
	if callbackTable[name] then
		return callbackTable[name](...)
	elseif mainObject and mainObject[name] then
		return mainObject[name](mainObject, ...)
	end
end
function SetCallback(name, func)
	callbackTable[name] = func
end
function GetCallback(name)
	return callbackTable[name]
end
function SetMainObject(obj)
	mainObject = obj
end

-- ===========================================================================
-- Image handles (identical to HeadlessWrapper.lua)
-- ===========================================================================

local imageHandleClass = { }
imageHandleClass.__index = imageHandleClass
function NewImageHandle()
	return setmetatable({ }, imageHandleClass)
end
function imageHandleClass:Load(fileName, ...)
	self.valid = true
end
function imageHandleClass:Unload()
	self.valid = false
end
function imageHandleClass:IsValid()
	return self.valid
end
function imageHandleClass:SetLoadingPriority(pri) end
function imageHandleClass:ImageSize()
	return 1, 1
end

-- ===========================================================================
-- Rendering / input / misc host stubs (identical to HeadlessWrapper.lua)
-- ===========================================================================

function RenderInit(flag, ...) end
function GetScreenSize()
	return 1920, 1080
end
function GetScreenScale()
	return 1
end
function GetVirtualScreenSize()
	return GetScreenSize()
end
function GetDPIScaleOverridePercent()
	return 1
end
function SetDPIScaleOverridePercent(scale) end
function SetClearColor(r, g, b, a) end
function SetDrawLayer(layer, subLayer) end
function SetViewport(x, y, width, height) end
function SetDrawColor(r, g, b, a) end
function GetDrawColor(r, g, b, a) end
function DrawImage(imgHandle, left, top, width, height, tcLeft, tcTop, tcRight, tcBottom) end
function DrawImageQuad(imageHandle, x1, y1, x2, y2, x3, y3, x4, y4, s1, t1, s2, t2, s3, t3, s4, t4) end
function DrawString(left, top, align, height, font, text) end
function DrawStringWidth(height, font, text)
	return 1
end
function DrawStringCursorIndex(height, font, text, cursorX, cursorY)
	return 0
end
function StripEscapes(text)
	return text:gsub("%^%d",""):gsub("%^x%x%x%x%x%x%x","")
end
function GetAsyncCount()
	return 0
end
function NewFileSearch() end
function SetWindowTitle(title) end
function GetCursorPos()
	return 0, 0
end
function SetCursorPos(x, y) end
function ShowCursor(doShow) end
function IsKeyDown(keyName) end
function Copy(text) end
function Paste() end
function GetTime()
	return 0
end
function GetScriptPath()
	return ""
end
function GetRuntimePath()
	return ""
end
function GetUserPath()
	return ""
end
function MakeDir(path) end
function RemoveDir(path) end
function SetWorkDir(path) end
function GetWorkDir()
	return ""
end
function LaunchSubScript(scriptText, funcList, subList, ...) end
function AbortSubScript(ssID) end
function IsSubScriptRunning(ssID) end
function LoadModule(fileName, ...)
	if not fileName:match("%.lua") then
		fileName = fileName .. ".lua"
	end
	local func, err = loadfile(fileName)
	if func then
		return func(...)
	else
		error("LoadModule() error loading '"..fileName.."': "..err)
	end
end
function PLoadModule(fileName, ...)
	if not fileName:match("%.lua") then
		fileName = fileName .. ".lua"
	end
	local func, err = loadfile(fileName)
	if func then
		return PCall(func, ...)
	else
		error("PLoadModule() error loading '"..fileName.."': "..err)
	end
end
function PCall(func, ...)
	local ret = { pcall(func, ...) }
	if ret[1] then
		table.remove(ret, 1)
		return nil, unpack(ret)
	else
		return ret[2]
	end
end
function ConPrintf(fmt, ...)
	stderrPrint(string.format(fmt, ...))
end
function ConPrintTable(tbl, noRecurse) end
function ConExecute(cmd) end
function ConClear() end
function SpawnProcess(cmdName, args) end
function OpenURL(url) end
function SetProfiling(isEnabled) end
function Restart() end
function Exit() end
function TakeScreenshot() end

---@return string? provider
---@return string? version
---@return number? status
function GetCloudProvider(fullPath)
	return nil, nil, nil
end

local l_require = require
function require(name)
	-- Hack to stop it looking for lcurl, which we don't really need
	if name == "lcurl.safe" then
		return
	end
	return l_require(name)
end

-- ===========================================================================
-- Real Deflate/Inflate via LuaJIT FFI + zlib, in the zlib format (with header)
-- that PoB's native host uses: share codes start with "eN" (0x78 0xDA). Inflate
-- also accepts gzip and, as a last resort, raw deflate.
--
-- Needed for: build import/export codes (paste-code and share-code flows)
-- and Timeless Jewel lookup tables (src/Modules/DataLegionLookUpTableHelper.lua),
-- both of which use the host Deflate/Inflate functions PoB expects the native
-- runtime to provide. Falls back to a no-op ("") on failure, same as the
-- stubbed original, so startup never crashes if zlib can't be found --
-- callers that need it (load_build_code/save_build_code) check for an empty
-- result and raise a clear RPC error instead.
-- ===========================================================================

local ffiOk, ffi = pcall(require, "ffi")
local zlib

if ffiOk then
	ffi.cdef[[
	typedef struct pob_mcp_z_stream {
		const uint8_t *next_in;
		unsigned int  avail_in;
		unsigned long total_in;
		uint8_t       *next_out;
		unsigned int  avail_out;
		unsigned long total_out;
		const char    *msg;
		void          *state;
		void          *zalloc;
		void          *zfree;
		void          *opaque;
		int            data_type;
		unsigned long  adler;
		unsigned long  reserved;
	} pob_mcp_z_stream;

	int deflateInit2_(pob_mcp_z_stream *strm, int level, int method, int windowBits, int memLevel, int strategy, const char *version, int stream_size);
	int deflate(pob_mcp_z_stream *strm, int flush);
	int deflateEnd(pob_mcp_z_stream *strm);
	int inflateInit2_(pob_mcp_z_stream *strm, int windowBits, const char *version, int stream_size);
	int inflate(pob_mcp_z_stream *strm, int flush);
	int inflateEnd(pob_mcp_z_stream *strm);
	]]

	local function loadZlib()
		local candidates = { }
		local explicit = os.getenv("POB_MCP_ZLIB_PATH")
		if explicit then
			candidates[#candidates + 1] = explicit
		end
		-- Bundled with every Windows PoB install/checkout, relative to CWD == <pob-install>/src
		candidates[#candidates + 1] = "../runtime/zlib1.dll"
		candidates[#candidates + 1] = "zlib1"
		candidates[#candidates + 1] = "z"
		candidates[#candidates + 1] = "libz.so.1"
		candidates[#candidates + 1] = "libz.dylib"
		for _, name in ipairs(candidates) do
			local ok, lib = pcall(ffi.load, name)
			if ok and lib then
				return lib
			end
		end
		return nil
	end
	zlib = loadZlib()
end

local Z_OK, Z_STREAM_END, Z_NO_FLUSH, Z_FINISH, Z_DEFLATED = 0, 1, 0, 4, 8
local ZLIB_VERSION = "1.2.11" -- only the major digit is actually checked by zlib

local function ffiDeflate(data, isGzip)
	if not zlib then error("zlib is not available on this system", 0) end
	local strm = ffi.new("pob_mcp_z_stream")
	local ret = zlib.deflateInit2_(strm, 9, Z_DEFLATED, isGzip and 31 or 15, 8, 0, ZLIB_VERSION, ffi.sizeof(strm))
	if ret ~= Z_OK then error("deflateInit2_ failed: code " .. ret, 0) end
	local inBuf = ffi.new("uint8_t[?]", #data, data)
	strm.next_in = inBuf
	strm.avail_in = #data
	local bufSize = 65536
	local outBuf = ffi.new("uint8_t[?]", bufSize)
	local chunks = { }
	repeat
		strm.next_out = outBuf
		strm.avail_out = bufSize
		ret = zlib.deflate(strm, Z_FINISH)
		if ret < Z_OK then
			zlib.deflateEnd(strm)
			error("deflate failed: code " .. ret, 0)
		end
		local have = bufSize - strm.avail_out
		if have > 0 then
			chunks[#chunks + 1] = ffi.string(outBuf, have)
		end
	until ret == Z_STREAM_END
	zlib.deflateEnd(strm)
	return table.concat(chunks)
end

local function ffiInflate(data, windowBits)
	if not zlib then error("zlib is not available on this system", 0) end
	local strm = ffi.new("pob_mcp_z_stream")
	local ret = zlib.inflateInit2_(strm, windowBits, ZLIB_VERSION, ffi.sizeof(strm))
	if ret ~= Z_OK then error("inflateInit2_ failed: code " .. ret, 0) end
	local inBuf = ffi.new("uint8_t[?]", #data, data)
	strm.next_in = inBuf
	strm.avail_in = #data
	local bufSize = 65536
	local outBuf = ffi.new("uint8_t[?]", bufSize)
	local chunks = { }
	local have = 0
	local iterations = 0
	repeat
		strm.next_out = outBuf
		strm.avail_out = bufSize
		ret = zlib.inflate(strm, Z_NO_FLUSH)
		if ret ~= Z_OK and ret ~= Z_STREAM_END then
			zlib.inflateEnd(strm)
			error("inflate failed: code " .. ret, 0)
		end
		have = bufSize - strm.avail_out
		if have > 0 then
			chunks[#chunks + 1] = ffi.string(outBuf, have)
		end
		iterations = iterations + 1
		if iterations > 100000 then
			zlib.inflateEnd(strm)
			error("inflate: too many iterations, aborting (likely corrupt input)", 0)
		end
	until ret == Z_STREAM_END or (strm.avail_in == 0 and have == 0)
	zlib.inflateEnd(strm)
	return table.concat(chunks)
end

function Deflate(data, isGzip)
	local ok, result = pcall(ffiDeflate, data, isGzip)
	if ok then
		return result
	end
	stderrPrint("[pob-mcp] Deflate unavailable: " .. tostring(result))
	return ""
end
function Inflate(data)
	-- 15 + 32: zlib or gzip header, detected by zlib; then raw deflate (-15).
	local ok, result = pcall(ffiInflate, data, 47)
	if ok and result ~= "" then
		return result
	end
	ok, result = pcall(ffiInflate, data, -15)
	if ok then
		return result
	end
	stderrPrint("[pob-mcp] Inflate unavailable: " .. tostring(result))
	return ""
end

-- ===========================================================================
-- Boot Path of Building
-- ===========================================================================

local bootOk, bootErr = pcall(function()
	dofile("Launch.lua")
	-- Deliberately NOT setting mainObject.continuousIntegrationMode: we want
	-- ModCache.lua to load normally for fast, accurate mod data, unlike the
	-- test harness which skips it to isolate mod-parsing changes.
	runCallback("OnInit")
	runCallback("OnFrame") -- need at least one frame for everything to initialise
	if mainObject.promptMsg then
		error("PoB reported a startup problem: " .. tostring(mainObject.promptMsg), 0)
	end
end)

if not bootOk then
	writeFrame({ id = json.null, error = { message = "bridge init failed: " .. tostring(bootErr) } })
	os.exit(1)
end

-- The build module; once a build is loaded, all the good stuff is in here.
local build = mainObject.main.modes["BUILD"]

-- ===========================================================================
-- Helpers
-- ===========================================================================

-- PoB swallows an error raised inside a frame and only shows it in its popup (promptMsg).
local function runFrame()
	mainObject.promptMsg = nil
	runCallback("OnFrame")
	local popup = mainObject.promptMsg
	if popup then
		mainObject.promptMsg = nil
		local message = StripEscapes(popup):gsub("^Error:%s*", ""):gsub("\n[^\n]*\nPress Enter.*$", "")
		error(message, 0)
	end
end

local function refreshBuild()
	build.buildFlag = true
	runFrame()
end

-- Opens a build from its XML (or a blank one). A failure leaves PoB unusable: the Python
-- side kills the engine when it sees this message.
local function openBuild(name, xml)
	mainObject.main:SetMode("BUILD", false, name, xml)
	local ok, err = pcall(runFrame)
	build = mainObject.main.modes["BUILD"]
	-- PoB closes a build it cannot read, and the switch to the build list is deferred.
	if not ok or mainObject.main.newMode or mainObject.main.mode ~= "BUILD"
		or not (build.calcsTab and build.calcsTab.mainOutput) then
		error("could not load the build: " .. tostring(err or "PoB closed it without a reason"), 0)
	end
end

local function ensureBuildLoaded()
	if not build or not build.calcsTab or not build.calcsTab.mainOutput then
		error("no build is loaded; call load_build_xml/load_build_code/new_build first", 0)
	end
end

local function isScalar(v)
	local t = type(v)
	return t == "number" or t == "string" or t == "boolean"
end

local function lines(list)
	local out = json.array({ })
	for _, line in ipairs(list or { }) do out[#out + 1] = line end
	return out
end

local function activeGemOf(group)
	for _, gem in ipairs(group.gemList or { }) do
		local effect = gem.gemData and gem.gemData.grantedEffect
		if effect and not effect.support then return gem end
	end
end

local function requireGroup(groupIndex)
	local group = build.skillsTab.socketGroupList[tonumber(groupIndex)]
	if not group then error("unknown socket group index " .. tostring(groupIndex), 0) end
	return group
end

-- An absent parameter and a JSON null mean the same.
local function optional(value)
	if value ~= json.null then return value end
end

-- A new gem as PoB's own UI creates it: without the enableGlobal flags a skill with a global
-- effect (Essence Drain, Contagion) is never active.
local function newGem(gemId, level, quality)
	return {
		nameSpec = "", gemId = gemId, level = level, quality = quality or 0,
		enabled = true, enableGlobal1 = true, enableGlobal2 = true,
	}
end

-- The skill PoB calculates for a group (nil when it has none).
local function mainActiveSkill(group)
	return group and group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
end

-- Some skills have several parts (PoB "stat sets") and PoB calculates one at a time.
local function partIndex(gem, effect)
	local index = gem.statSet and gem.statSet[effect.id]
	return index and effect.statSets[index] and index or 1
end

local function partLabel(set, index)
	return set.label or "Part " .. index
end

-- The parts of a gem's skill: the first of its active effects that has more than one.
local function partsOf(gem)
	local data = gem.gemData
	for _, effect in ipairs(data and (data.grantedEffectList or { data.grantedEffect }) or { }) do
		if not effect.support and effect.statSets and #effect.statSets > 1 then
			local parts = json.array({ })
			for index, set in ipairs(effect.statSets) do parts[index] = { index = index, label = partLabel(set, index) } end
			return parts, partIndex(gem, effect), effect
		end
	end
end

local function charmLimit()
	return build.calcsTab.mainOutput.CharmLimit or 0
end

-- A slot the build does not have: one PoB hides (Ring 3), or a charm slot above the calculated
-- limit (PoB still shows the first three, but a charm there adds nothing). PoB
-- also hides the weapon swap, which does exist; tree jewel sockets go by their allocation.
local function hiddenSlot(slot)
	if slot.weaponSet or slot.nodeId then return false end
	local charm = tonumber(slot.slotName:match("^Charm (%d+)$"))
	if charm and charm > charmLimit() then return true end
	local shown = slot.shown
	if type(shown) == "function" then shown = shown(slot) end
	return not shown
end

-- The item slot of a skill group, nil for none.
local function groupSlot(value)
	local slot = optional(value)
	if slot and not build.itemsTab.slots[slot] then error("unknown slot " .. tostring(slot), 0) end
	return slot
end

local function byName(a, b)
	if a.name ~= b.name then return a.name < b.name end
	return (a.gemId or a.raw) < (b.gemId or b.raw)
end

local configOptions
local function configOption(var)
	if not configOptions then
		configOptions = { }
		for _, opt in ipairs(LoadModule("Modules/ConfigOptions")) do
			if opt.var then configOptions[opt.var] = opt end
		end
	end
	return configOptions[var]
end

local function configDefault(opt)
	if opt.defaultState ~= nil then return opt.defaultState end
	if opt.defaultIndex then return opt.list[opt.defaultIndex].val end
end

local function listEntry(opt, value)
	for _, entry in ipairs(opt.list) do
		if entry.val == value or (type(value) == "string" and tostring(entry.val) == value) then
			return entry
		end
	end
end

local NUMERIC_TYPES = { count = true, integer = true, countAllowZero = true, float = true }

-- The value to store, with the option's own type; raises when it does not fit.
local function typedConfigValue(opt, value)
	local expected
	if opt.type == "check" then
		if type(value) == "boolean" then return value end
		expected = "a boolean"
	elseif NUMERIC_TYPES[opt.type] then
		if type(value) == "number" and (opt.type ~= "integer" or value % 1 == 0) then return value end
		expected = opt.type == "integer" and "a whole number" or "a number"
	elseif opt.type == "list" then
		local entry = listEntry(opt, value)
		if entry then return entry.val end
		local accepted = { }
		for _, e in ipairs(opt.list) do accepted[#accepted + 1] = tostring(e.val) end
		expected = "one of " .. table.concat(accepted, ", ")
	else
		if type(value) == "string" then return value end
		expected = "a string"
	end
	error("invalid value for " .. opt.var .. ": expected " .. expected, 0)
end

local function activeConfigSet()
	return build.configTab.configSets[build.configTab.activeConfigSetId]
end

local function setConfigValue(var, value)
	value = optional(value)
	local configSet = activeConfigSet()
	if var == "customMods" then
		-- Not a ConfigOptions entry: PoB keeps it as a list of blocks of the config set.
		if value ~= nil then value = typedConfigValue({ var = var, type = "text" }, value) end
		if configSet.customModsList then
			configSet.customModsList = { { title = "Default", enabled = true, text = value or "" } }
			configSet.input.customMods = nil
		else
			configSet.input.customMods = value
		end
	else
		local opt = configOption(var)
		if not opt then error("unknown config option " .. tostring(var) .. "; see list_config_options", 0) end
		if value == nil then
			value = configDefault(opt)
		else
			value = typedConfigValue(opt, value)
		end
		configSet.input[var] = value
	end
	build.configTab:BuildModList()
	refreshBuild()
	return value
end

-- Value and label of a list option as PoB applies it (unset means the default).
local function optionInUse(var)
	local opt = configOption(var)
	local value = activeConfigSet().input[var]
	if value == nil then value = configDefault(opt) end
	local entry = listEntry(opt, value)
	return value, entry and entry.label or json.null
end

local function assumptions()
	local penalty, stage = optionInUse("resistancePenalty")
	local _, enemy = optionInUse("enemyIsBoss")
	local group = build.skillsTab.socketGroupList[build.mainSocketGroup or 0]
	local skill = mainActiveSkill(group)
	local part, otherParts = json.null, json.array({ })
	if skill then
		local effect = skill.activeEffect.grantedEffect
		if effect.statSets and #effect.statSets > 1 then
			local chosen = partIndex(skill.activeEffect.srcInstance, effect)
			for index, set in ipairs(effect.statSets) do
				local label = partLabel(set, index)
				if index == chosen then part = label else otherParts[#otherParts + 1] = label end
			end
		end
	end
	return {
		level = build.characterLevel,
		levelAuto = build.characterLevelAutoMode and true or false,
		resistancePenalty = penalty,
		campaignStage = stage,
		enemy = enemy,
		mainSkill = skill and skill.activeEffect.grantedEffect.name or json.null,
		mainSkillPart = part,
		mainSkillOtherParts = otherParts,
	}
end

local function pointsState()
	local used, _, _, _, set1, set2, set3 = build.spec:CountAllocNodes()
	-- A weapon set point pays for a node in every set, so only the most used set costs points.
	used = used - (set1 + set2 + (set3 or 0) - math.max(set1, set2, set3 or 0))
	if build.characterLevelAutoMode then
		return { used = used, available = json.null, overBudget = false, levelAuto = true }
	end
	local questPoints = 0
	for _, act in ipairs(build.acts) do
		if act.level <= build.characterLevel then questPoints = act.questPoints end
	end
	local available = build.characterLevel - 1 + questPoints + (build.calcsTab.mainOutput.ExtraPoints or 0)
	return { used = used, available = available, overBudget = used > available, levelAuto = false }
end

local function budgetWarning(points)
	if points.overBudget then
		return string.format("over the passive point budget: %d used, %d available at level %d "
			.. "(assumes the quest points of the acts reached were collected)",
			points.used, points.available, build.characterLevel)
	end
end

local function pathCost(node)
	if not node.path then return json.null end
	return node.isFreeAllocate and 0 or #node.path
end

-- The choices of a "choice node" (quest rewards on PoB 0.27+), [] for any other node.
local function choiceOptions(id)
	local node = build.spec.tree.nodes[id]
	local out = json.array({ })
	if node and node.isMultipleChoiceVariant then
		for _, option in ipairs(node.options) do
			out[#out + 1] = { effectId = option.effectId, name = option.name, stats = lines(option.stats) }
		end
	end
	return out
end

local function chosenOption(id)
	local override = build.spec.hashOverrides[id]
	for _, option in ipairs(choiceOptions(id)) do
		if override and option.effectId == override.variantEffectId then return option end
	end
	return json.null
end

local function describeOptions(options)
	local out = { }
	for _, option in ipairs(options) do
		out[#out + 1] = string.format("%s (%s: %s)", option.name, tostring(option.effectId), table.concat(option.stats, ", "))
	end
	return table.concat(out, "; ")
end

local function findOption(id, nodeName, wanted)
	local options = choiceOptions(id)
	if #options == 0 then error(nodeName .. " has no options", 0) end
	local matches = { }
	for _, option in ipairs(options) do
		if option.effectId == tonumber(wanted) then return option end
		if option.name:lower() == tostring(wanted):lower() then matches[#matches + 1] = option end
	end
	if #matches == 1 then return matches[1] end
	if #matches > 1 then
		error("ambiguous option " .. tostring(wanted) .. ", pass an effectId: " .. describeOptions(matches), 0)
	end
	error("unknown option " .. tostring(wanted) .. " for " .. nodeName .. "; options: " .. describeOptions(options), 0)
end

-- Allocates a node (or changes the variant of an allocated choice); every check runs
-- before the spec changes. Returns the chosen option of a choice node.
local function allocPassive(node, wanted)
	local spec = build.spec
	-- The live node's dn becomes the option name once a choice is made.
	local name = (spec.tree.nodes[node.id] or node).dn
	wanted = optional(wanted)
	local option
	if wanted ~= nil then option = findOption(node.id, name, wanted) end
	if node.alloc then
		local override = spec.hashOverrides[node.id]
		if not option or (override and override.variantEffectId == option.effectId) then
			error(name .. " is already allocated", 0)
		end
	else
		if not node.path then error(name .. " cannot be reached from this build", 0) end
		spec:AllocNode(node)
		if not node.alloc then error(name .. " cannot be allocated", 0) end
	end
	if option then
		spec:SwitchVariantNode(node.id, option.effectId)
		spec:BuildAllDependsAndPaths()
	end
	refreshBuild()
	if node.isMultipleChoiceVariant then return chosenOption(node.id) end
end

-- Quest rewards are data.questRewards up to PoB 0.25 and tree nodes from 0.27 on.
-- Returns (rewards, nil), (nil, nodes), or nothing when this PoB has neither.
local function questSource()
	if data.questRewards then return data.questRewards end
	local nodes = { }
	for _, node in pairs(build.spec.tree.nodes) do
		if node.isQuestReward then nodes[#nodes + 1] = node end
	end
	if #nodes > 0 then
		table.sort(nodes, function(a, b) return a.id < b.id end)
		return nil, nodes
	end
end

local NO_QUESTS_ERROR = "this PoB version and tree expose no quest rewards"

-- ===========================================================================
-- RPC methods
-- ===========================================================================

local methods = { }

methods.list_gems = function(params)
	params = params or { }
	local query = params.query and tostring(params.query):lower() or nil
	local onlySupports = params.onlySupports
	local limit = tonumber(params.limit) or 50
	local out = json.array({ })
	local total = 0
	for gemId, gemData in pairs(data.gems) do
		local isSupport = (gemData.grantedEffect and gemData.grantedEffect.support) and true or false
		local include = true
		if onlySupports ~= nil then
			include = (isSupport == onlySupports)
		end
		if include and query then
			local nameMatches = gemData.name and gemData.name:lower():find(query, 1, true)
			include = gemId:lower():find(query, 1, true) ~= nil or nameMatches ~= nil
		end
		if include then
			total = total + 1
			out[#out + 1] = { gemId = gemId, name = gemData.name or gemId, isSupport = isSupport }
		end
	end
	table.sort(out, byName)
	while #out > math.max(limit, 0) do table.remove(out) end
	return { gems = out, total = total, truncated = (total > #out) }
end

methods.ping = function()
	return { ok = true, buildLoaded = (build ~= nil and build.calcsTab ~= nil and build.calcsTab.mainOutput ~= nil) }
end

methods.new_build = function(params)
	openBuild((params and params.name) or "New Build")
	return { ok = true }
end

methods.load_build_xml = function(params)
	if not params or not params.xml or params.xml == "" then
		error("params.xml is required", 0)
	end
	openBuild(params.name or "", params.xml)
	return { ok = true }
end

methods.load_build_code = function(params)
	if not params or not params.code or params.code == "" then
		error("params.code is required", 0)
	end
	local code = params.code:gsub("%s+", ""):gsub("-", "+"):gsub("_", "/")
	local ok, decoded = pcall(common.base64.decode, code)
	if not ok or not decoded then
		error("failed to base64-decode build code: " .. tostring(decoded), 0)
	end
	local xmlText = Inflate(decoded)
	if not xmlText or xmlText == "" then
		error("failed to decode build code: zlib inflate produced no output (see stderr for the underlying zlib error, or pass raw XML via load_build_xml instead)", 0)
	end
	return methods.load_build_xml({ xml = xmlText, name = params.name })
end

methods.save_build_xml = function()
	ensureBuildLoaded()
	return { xml = build:SaveDB("code"), name = build.buildName }
end

methods.save_build_code = function()
	ensureBuildLoaded()
	local xmlText = build:SaveDB("code")
	local deflated = Deflate(xmlText)
	if not deflated or deflated == "" then
		error("zlib is not available: cannot produce a share code; use save_build_xml instead", 0)
	end
	local code = common.base64.encode(deflated):gsub("+", "-"):gsub("/", "_")
	return { code = code }
end

methods.get_stats = function(params)
	ensureBuildLoaded()
	local output = build.calcsTab.mainOutput
	local stats = { }
	local missingFields = json.array({ })
	if params and params.fields then
		for _, key in ipairs(params.fields) do
			if isScalar(output[key]) then
				stats[key] = output[key]
			else
				missingFields[#missingFields + 1] = key
			end
		end
	else
		for key, value in pairs(output) do
			if isScalar(value) then
				stats[key] = value
			end
		end
	end
	return { stats = stats, assumptions = assumptions(), missingFields = missingFields }
end

methods.list_stat_keys = function()
	ensureBuildLoaded()
	local keys = json.array({ })
	for key, value in pairs(build.calcsTab.mainOutput) do
		if isScalar(value) then
			keys[#keys + 1] = key
		end
	end
	table.sort(keys)
	return { keys = keys }
end

methods.get_character = function()
	ensureBuildLoaded()
	local spec = build.spec
	local result = {
		level = build.characterLevel,
		buildName = build.buildName,
		classId = spec.curClassId,
		ascendClassId = spec.curAscendClassId,
		secondaryAscendClassId = spec.curSecondaryAscendClassId,
		mainSocketGroup = build.mainSocketGroup,
	}
	pcall(function()
		result.className = spec.tree.classes[spec.curClassId].name
	end)
	pcall(function()
		local classData = spec.tree.classes[spec.curClassId]
		if spec.curAscendClassId and spec.curAscendClassId ~= 0 then
			result.ascendClassName = classData.classes[spec.curAscendClassId].name
		end
	end)
	return result
end

methods.get_tree_state = function()
	ensureBuildLoaded()
	local allocIds = json.array({ })
	for id, node in pairs(build.spec.nodes) do
		if node.alloc then
			allocIds[#allocIds + 1] = id
		end
	end
	table.sort(allocIds)
	return {
		classId = build.spec.curClassId,
		ascendClassId = build.spec.curAscendClassId,
		-- #allocIds (not CountAllocNodes(), which excludes the automatic class-start
		-- node) so this always agrees with the length of allocatedNodes below.
		allocatedNodeCount = #allocIds,
		allocatedNodes = allocIds,
		points = pointsState(),
	}
end

methods.node_info = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id (node id) is required", 0) end
	local node = build.spec.nodes[id] or build.spec.tree.nodes[id]
	if not node then error("unknown node id " .. tostring(params.id), 0) end
	return {
		id = node.id,
		name = node.dn or node.name,
		type = node.type,
		stats = json.array(node.sd or { }),
		allocated = node.alloc == true,
		pathCost = pathCost(node),
		ascendancyName = node.ascendancyName or json.null,
		options = choiceOptions(id),
	}
end

methods.search_tree = function(params)
	ensureBuildLoaded()
	params = params or { }
	local query = params.query and tostring(params.query):lower() or nil
	local wantType = params.type
	local ascendFilter = params.ascendancyName -- nil = no filter; false/"" = main tree only; a name = just that ascendancy
	local limit = tonumber(params.limit) or 200
	local results = json.array({ })
	for id, node in pairs(build.spec.nodes) do
		local include = true
		if wantType and node.type ~= wantType then
			include = false
		end
		if include and ascendFilter ~= nil then
			if ascendFilter == false or ascendFilter == "" then
				include = node.ascendancyName == nil
			else
				include = node.ascendancyName == ascendFilter
			end
		end
		if include and query then
			local haystack = (node.dn or node.name or ""):lower()
			if not haystack:find(query, 1, true) then
				local foundInStats = false
				if node.sd then
					for _, line in ipairs(node.sd) do
						if line:lower():find(query, 1, true) then
							foundInStats = true
							break
						end
					end
				end
				include = foundInStats
			end
		end
		if include then
			results[#results + 1] = {
				id = id,
				name = node.dn or node.name,
				type = node.type,
				stats = json.array(node.sd or { }),
				allocated = node.alloc == true,
				ascendancyName = node.ascendancyName or json.null,
				pathCost = pathCost(node),
			}
		end
	end
	table.sort(results, function(a, b)
		local costA = tonumber(a.pathCost) or math.huge
		local costB = tonumber(b.pathCost) or math.huge
		if costA ~= costB then return costA < costB end
		return a.id < b.id
	end)
	local total = #results
	while #results > math.max(limit, 0) do table.remove(results) end
	return { nodes = results, total = total, truncated = (total > #results) }
end

methods.alloc_node = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id (node id) is required", 0) end
	local node = build.spec.nodes[id]
	if not node then error("unknown node id " .. tostring(params.id), 0) end
	local chosen = allocPassive(node, params.option)
	local points = pointsState()
	return { ok = true, chosen = chosen, points = points, warning = budgetWarning(points) }
end

methods.dealloc_node = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id (node id) is required", 0) end
	local node = build.spec.nodes[id]
	if not node then error("unknown node id " .. tostring(params.id), 0) end
	build.spec:DeallocNode(node)
	refreshBuild()
	return { ok = true, points = pointsState() }
end

methods.node_path_cost = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id (node id) is required", 0) end
	local node = build.spec.nodes[id]
	if not node then error("unknown node id " .. tostring(params.id), 0) end
	return {
		cost = pathCost(node),
		alreadyAllocated = node.alloc == true,
	}
end

methods.list_classes = function()
	ensureBuildLoaded()
	local classes = json.array({ })
	for classId, classData in pairs(build.spec.tree.classes) do
		local ascendancies = json.array({ })
		if classData.classes then
			for ascendId, ascendData in pairs(classData.classes) do
				if ascendId ~= 0 then
					ascendancies[#ascendancies + 1] = { id = ascendId, name = ascendData.name }
				end
			end
			table.sort(ascendancies, function(a, b) return a.id < b.id end)
		end
		classes[#classes + 1] = { id = classId, name = classData.name, ascendancies = ascendancies }
	end
	table.sort(classes, function(a, b) return a.id < b.id end)
	return { classes = classes }
end

methods.select_class = function(params)
	ensureBuildLoaded()
	if not params then error("params.classId is required", 0) end
	-- PoB's own SelectClass/SelectAscendClass mutate spec state before fully
	-- validating an id (e.g. an invalid classId leaves curClassId set to the
	-- bad value and then errors deeper in), so this snapshots first and rolls
	-- back through the same tested load_build_xml path on any failure --
	-- callers should never see a partially-applied class change.
	local snapshot = build:SaveDB("select_class_snapshot")
	local buildName = build.buildName
	local ok, err = pcall(function()
		if params.classId ~= nil then
			local classId = tonumber(params.classId)
			if not classId or not build.spec.tree.classes[classId] then
				error("unknown class id " .. tostring(params.classId), 0)
			end
		end
		-- every id is checked before the spec changes
		local classId = tonumber(params.classId) or build.spec.curClassId
		local ascendId = tonumber(params.ascendClassId)
		if params.ascendClassId ~= nil and not (ascendId and build.spec.tree.classes[classId].classes[ascendId]) then
			error("unknown ascendancy id " .. tostring(params.ascendClassId), 0)
		end
		local secondaryId = tonumber(params.secondaryAscendClassId)
		if params.secondaryAscendClassId ~= nil and secondaryId ~= 0
			and not (secondaryId and (build.spec.tree.alternate_ascendancies or { })[secondaryId]) then
			error("unknown secondary ascendancy id " .. tostring(params.secondaryAscendClassId), 0)
		end
		if params.classId ~= nil then
			build.spec:SelectClass(classId)
		end
		if params.ascendClassId ~= nil then
			build.spec:SelectAscendClass(ascendId)
		end
		if params.secondaryAscendClassId ~= nil then
			build.spec:SelectSecondaryAscendClass(tonumber(params.secondaryAscendClassId))
		end
	end)
	if not ok then
		methods.load_build_xml({ xml = snapshot, name = buildName })
		error("select_class failed and was rolled back: " .. tostring(err) .. " (use list_classes for valid ids)", 0)
	end
	refreshBuild()
	return { ok = true }
end

-- A build can hold several named passive tree specs (PoB's "Manage Trees" popup) and
-- switch between them; build.spec always points at whichever one is active. Every
-- existing tree tool (get_tree_state, alloc_node, search_tree, ...) already reads
-- through build.spec dynamically, so switching specs here makes them operate on the
-- newly-active one automatically -- no changes needed there.

methods.list_specs = function()
	ensureBuildLoaded()
	local specs = json.array({ })
	for index, spec in ipairs(build.treeTab.specList) do
		local ascendName = spec.curAscendClassName
		-- Count directly (not spec:CountAllocNodes(), which excludes the automatic
		-- class-start node) so this always agrees with get_tree_state's count for
		-- the same spec.
		local allocCount = 0
		for _, node in pairs(spec.nodes) do
			if node.alloc then
				allocCount = allocCount + 1
			end
		end
		specs[#specs + 1] = {
			index = index,
			title = spec.title or "Default",
			className = spec.curClassName,
			ascendClassName = (ascendName and ascendName ~= "None") and ascendName or json.null,
			allocatedNodeCount = allocCount,
			treeVersion = spec.treeVersion,
			active = (index == build.treeTab.activeSpec),
		}
	end
	return { specs = specs, activeSpec = build.treeTab.activeSpec }
end

methods.select_spec = function(params)
	ensureBuildLoaded()
	local index = tonumber(params and params.index)
	if not index then error("params.index is required", 0) end
	if not build.treeTab.specList[index] then error("unknown spec index " .. tostring(params.index), 0) end
	build.treeTab:SetActiveSpec(index)
	refreshBuild()
	return { ok = true }
end

methods.create_spec = function(params)
	ensureBuildLoaded()
	local newSpec = construct("PassiveSpec", build, build.spec.treeVersion)
	newSpec.title = (params and params.title) or "New Tree"
	newSpec:SelectClass(build.spec.curClassId)
	newSpec:SelectAscendClass(build.spec.curAscendClassId)
	newSpec:SelectSecondaryAscendClass(build.spec.curSecondaryAscendClassId)
	table.insert(build.treeTab.specList, newSpec)
	local newIndex = #build.treeTab.specList
	if not params or params.activate ~= false then
		build.treeTab:SetActiveSpec(newIndex)
	end
	refreshBuild()
	return { ok = true, index = newIndex }
end

methods.copy_spec = function(params)
	ensureBuildLoaded()
	local sourceIndex = tonumber(params and params.sourceIndex) or build.treeTab.activeSpec
	if not build.treeTab.specList[sourceIndex] then error("unknown spec index " .. tostring(sourceIndex), 0) end
	build.treeTab:CopyTree(sourceIndex, params and params.title)
	local newIndex = #build.treeTab.specList
	if not params or params.activate ~= false then
		build.treeTab:SetActiveSpec(newIndex)
	end
	refreshBuild()
	return { ok = true, index = newIndex }
end

methods.rename_spec = function(params)
	ensureBuildLoaded()
	local index = tonumber(params and params.index)
	if not index then error("params.index is required", 0) end
	local spec = build.treeTab.specList[index]
	if not spec then error("unknown spec index " .. tostring(params.index), 0) end
	if not params.title then error("params.title is required", 0) end
	spec.title = params.title
	return { ok = true }
end

methods.delete_spec = function(params)
	ensureBuildLoaded()
	local index = tonumber(params and params.index)
	if not index then error("params.index is required", 0) end
	if not build.treeTab.specList[index] then error("unknown spec index " .. tostring(params.index), 0) end
	if #build.treeTab.specList <= 1 then error("cannot delete the only remaining tree spec", 0) end
	local active = build.treeTab.activeSpec
	table.remove(build.treeTab.specList, index)
	-- Removing at or before the active spec shifts it one position down.
	if index <= active then
		build.treeTab:SetActiveSpec(math.max(1, active - 1))
	end
	refreshBuild()
	return { ok = true }
end

methods.list_slots = function()
	ensureBuildLoaded()
	local slots = json.array({ })
	for _, slot in ipairs(build.itemsTab.orderedSlots) do
		local itemName = json.null
		if slot.selItemId and slot.selItemId ~= 0 and build.itemsTab.items[slot.selItemId] then
			itemName = build.itemsTab.items[slot.selItemId].name
		end
		if itemName ~= json.null or not hiddenSlot(slot) then
			slots[#slots + 1] = {
				slot = slot.slotName,
				itemId = slot.selItemId or 0,
				itemName = itemName,
			}
		end
	end
	return { slots = slots }
end

-- Everything a build page shows (equipment with its mods, skills with their gems),
-- in one call: what a pobb.in/Maxroll-style sheet needs, nothing for the model.

local function modLines(item, lines, kind)
	local out = json.array({ })
	for _, modLine in ipairs(lines or { }) do
		if item:CheckModLineVariant(modLine) then
			local ok, text = pcall(itemLib.formatModLine, modLine, false, true)
			if not ok then text = modLine.line end
			if text then
				text = text:gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", "")
				local flavour = kind
				if modLine.fractured then flavour = "fractured"
				elseif modLine.crafted then flavour = "crafted"
				elseif modLine.desecrated then flavour = "desecrated"
				elseif modLine.mutated then flavour = "mutated" end
				out[#out + 1] = { text = text, kind = flavour, unsupported = modLine.extra and true or false }
			end
		end
	end
	return out
end

local function itemSheet(item)
	local sheet = {
		name = item.title or item.name or json.null,
		base = item.baseName or json.null,
		rarity = item.rarity or json.null,
		type = item.type or json.null,
		twoHanded = (data.weaponTypeInfo[item.type or ""] or { }).oneHand == false,
		itemLevel = item.itemLevel or json.null,
		quality = item.quality or json.null,
		corrupted = item.corrupted and true or false,
		requiredLevel = item.requirements and item.requirements.level or json.null,
		enchants = modLines(item, item.enchantModLines, "enchant"),
		runes = modLines(item, item.runeModLines, "rune"),
		implicits = modLines(item, item.implicitModLines, "implicit"),
		explicits = modLines(item, item.explicitModLines, "explicit"),
	}
	if item.armourData then
		local a = item.armourData
		if (a.Armour or 0) + (a.Evasion or 0) + (a.EnergyShield or 0) + (a.BlockChance or 0) > 0 then
			sheet.defences = {
				armour = a.Armour or 0,
				evasion = a.Evasion or 0,
				energyShield = a.EnergyShield or 0,
				block = a.BlockChance or 0,
			}
		end
	end
	local weapon = item.weaponData and item.weaponData[1]
	if weapon and weapon.AttackRate then
		sheet.weapon = {
			physicalMin = weapon.PhysicalMin or 0, physicalMax = weapon.PhysicalMax or 0,
			attackRate = weapon.AttackRate, critChance = weapon.CritChance or 0,
			dps = weapon.TotalDPS or 0,
		}
	end
	return sheet
end

methods.build_sheet = function()
	ensureBuildLoaded()
	local equipment = json.array({ })
	for _, slot in ipairs(build.itemsTab.orderedSlots) do
		local item = slot.selItemId and slot.selItemId ~= 0 and build.itemsTab.items[slot.selItemId]
		if item and not (slot.nodeId and not build.spec.allocNodes[slot.nodeId]) then
			local ok, sheet = pcall(itemSheet, item)
			if ok then
				sheet.slot = slot.slotName
				equipment[#equipment + 1] = sheet
			else
				equipment[#equipment + 1] = { slot = slot.slotName, name = item.name, error = tostring(sheet) }
			end
		end
	end
	local skills = json.array({ })
	for i, group in ipairs(build.skillsTab.socketGroupList) do
		local gems = json.array({ })
		for _, gem in ipairs(group.gemList) do
			local data = gem.gemData
			local effect = data and data.grantedEffect
			local colour = json.null
			if data then
				-- A gem's colour is its main attribute requirement.
				local str, dex, int = data.reqStr or 0, data.reqDex or 0, data.reqInt or 0
				if str + dex + int > 0 then
					colour = (str >= dex and str >= int and "str") or (dex >= int and "dex") or "int"
				end
			end
			local name = (data and data.name) or gem.nameSpec
			if name and name ~= "" then
				gems[#gems + 1] = {
					name = name,
					level = gem.level or json.null,
					quality = gem.quality or 0,
					support = (effect and effect.support) and true or false,
					enabled = gem.enabled ~= false,
					colour = colour,
					tags = (data and data.tagString) or json.null,
					icon = (effect and effect.icon) or json.null,
					gameId = (data and data.gameId) or json.null,
				}
			end
		end
		if #gems > 0 then
			skills[#skills + 1] = {
				label = (group.label ~= "" and group.label) or json.null,
				slot = group.slot or json.null,
				enabled = group.enabled ~= false,
				main = build.mainSocketGroup == i,
				gems = gems,
			}
		end
	end
	-- Quest rewards and whether the build counts each one: its Configuration tab (a box for a
	-- fixed reward, a choice for "one of") or, from PoB 0.27 on, nodes of the passive tree.
	local quests, questsError = json.array({ }), nil
	local input = build.configTab and build.configTab.input or { }
	local rewards, questNodes = questSource()
	for _, quest in ipairs(rewards or { }) do
		local entry = {
			act = quest.Act,
			chapter = quest.Description,
			area = quest.Area,
			quest = quest.Info,
			areaLevel = quest.AreaLevel or json.null,
			reward = quest.Stat or json.null,
			options = json.array({ }),
			points = quest.questPoints or 0,
			taken = json.null,
			chosen = json.null,
		}
		for _, option in ipairs(quest.Options or { }) do entry.options[#entry.options + 1] = option end
		if quest.useConfig ~= false then
			local value = input["quest" .. quest.Description .. quest.Area .. quest.Info]
			if quest.Stat then
				entry.taken = value ~= false
			else
				entry.chosen = (value and value ~= "None") and value or json.null
				entry.taken = entry.chosen ~= json.null
			end
		end
		quests[#quests + 1] = entry
	end
	for _, node in ipairs(questNodes or { }) do
		quests[#quests + 1] = {
			nodeId = node.id,
			quest = node.dn,
			reward = not node.isMultipleChoiceVariant and table.concat(node.stats or { }, ", ") or json.null,
			options = choiceOptions(node.id),
			points = 0,
			taken = build.spec.allocNodes[node.id] ~= nil,
			chosen = chosenOption(node.id),
			act = json.null, chapter = json.null, area = json.null, areaLevel = json.null,
		}
	end
	if not rewards and not questNodes then
		quests, questsError = json.null, NO_QUESTS_ERROR
	end
	-- Allocated passives (layout: tree_layout, once per tree version). `set`: 1 or 2 for a
	-- weapon set passive; name/stats only when the build changed the node (attribute choice).
	local spec = build.spec
	local allocated = json.array({ })
	for id, node in pairs(spec.allocNodes) do
		local base = spec.tree.nodes[id]
		local entry = { id = id, set = (node.allocMode and node.allocMode ~= 0) and node.allocMode or json.null }
		if base and node.dn ~= base.dn then
			entry.name = node.dn
			local stats = json.array({ })
			for _, line in ipairs(node.sd or { }) do stats[#stats + 1] = line end
			entry.stats = stats
		end
		allocated[#allocated + 1] = entry
	end
	local tree = {
		version = spec.treeVersion,
		classId = spec.curClassId,
		ascendancy = json.null,
		allocated = allocated,
	}
	pcall(function()
		local class = spec.tree.classes[spec.curClassId]
		tree.className = class.name
		if spec.curAscendClassId and spec.curAscendClassId ~= 0 then
			tree.ascendancy = class.classes[spec.curAscendClassId].name
		end
	end)
	return {
		character = methods.get_character(), equipment = equipment, skills = skills, quests = quests, tree = tree,
		questsError = questsError,
	}
end

-- The passive tree's geometry, the same for every build on a tree version: nodes (position,
-- kind, name, stats, icon) and the links between them (a straight line, or an arc of a
-- circle `{cx, cy, r}` when the game draws the link along an orbit). Positions are PoB's.
methods.tree_layout = function()
	ensureBuildLoaded()
	local tree = build.spec.tree
	local function sprite(name)
		for file, coords in pairs(tree.spriteCoords or { }) do
			local c = name and coords[name]
			if c then return { file = file, sx = c.x, sy = c.y, sw = c.w, sh = c.h } end
		end
	end
	-- Group halos: "image only" nodes in the middle of a group (Lightning Mastery...) carry a
	-- coloured art (activeEffectImage). PoB draws it faint; the game lights it up once a node
	-- of the group is allocated. Shared crops in `effects`; each decoration gives its index,
	-- its drawn size and the nodes it is linked to.
	local effects, effectIndex = json.array({ }), { }
	local decorations = json.array({ })
	local nodes = json.array({ })
	for id, node in pairs(tree.nodes) do
		if node.x and node.type == "OnlyImage" then
			local crop = node.activeEffectImage and sprite(node.activeEffectImage)
			if crop then
				if not effectIndex[node.activeEffectImage] then
					effects[#effects + 1] = crop
					effectIndex[node.activeEffectImage] = #effects
				end
				local near = json.array({ })
				local group = node.group or { }
				for _, other in ipairs(group.nodes or group.n or { }) do
					if tonumber(other) ~= id then near[#near + 1] = tonumber(other) end
				end
				for _, connection in ipairs(node.connections or { }) do near[#near + 1] = connection.id end
				local width = (node.targetSize and node.targetSize.width) or 380 * tree.scaleImage
				decorations[#decorations + 1] = {
					x = math.floor(node.x + 0.5), y = math.floor(node.y + 0.5),
					effect = effectIndex[node.activeEffectImage], size = 2 * width, near = near,
				}
			end
		elseif node.x then
			local stats = json.array({ })
			for _, line in ipairs(node.sd or { }) do stats[#stats + 1] = line end
			nodes[#nodes + 1] = {
				id = id,
				x = math.floor(node.x + 0.5),
				y = math.floor(node.y + 0.5),
				type = node.type,
				name = node.dn or json.null,
				stats = stats,
				icon = node.icon or json.null,
				ascendancy = node.ascendancyName or json.null,
				attribute = node.isAttribute and true or false,
				classStart = node.classesStart and true or false,
			}
		end
	end
	local links = json.array({ })
	for _, node in pairs(tree.nodes) do
		for _, connection in ipairs(node.connections or { }) do
			local other = tree.nodes[connection.id]
			if other and node.x and other.x and node.id ~= other.id
				and node.type ~= "OnlyImage" and other.type ~= "OnlyImage"
				and node.ascendancyName == other.ascendancyName
				and not node.classesStart and not other.classesStart then
				local link = { a = node.id, b = other.id }
				local orbit = connection.orbit or 0
				if orbit ~= 0 and tree.orbitRadii[math.abs(orbit) + 1] then
					local r = tree.orbitRadii[math.abs(orbit) + 1] * tree.scaleImage
					local dx, dy = other.x - node.x, other.y - node.y
					local dist = math.sqrt(dx * dx + dy * dy)
					if dist > 0 and dist < r * 2 then
						local perp = math.sqrt(r * r - dist * dist / 4) * (orbit > 0 and 1 or -1)
						link.arc = {
							cx = node.x + dx / 2 + perp * (dy / dist),
							cy = node.y + dy / 2 - perp * (dx / dist),
							r = r,
						}
					end
				elseif node.g == other.g and node.o == other.o and node.group and node.o ~= 0 then
					link.arc = {
						cx = node.group.x * tree.scaleImage,
						cy = node.group.y * tree.scaleImage,
						r = tree.orbitRadii[node.o + 1] * tree.scaleImage,
					}
				end
				links[#links + 1] = link
			end
		end
	end
	-- Class portraits (tree centre) and ascendancy backgrounds: a crop of a sprite sheet in
	-- TreeData/<version>/, drawn centred on (x, y), `size` tree units wide (as PoB draws it).
	local function art(background, name, width)
		local crop = background and sprite(name or background.image)
		if not crop then return json.null end
		crop.x = (background.x or 0) * tree.scaleImage
		crop.y = (background.y or 0) * tree.scaleImage
		crop.size = 2 * (width or background.width or crop.sw) * tree.scaleImage
		return crop
	end
	local classes = json.array({ })
	for id, class in pairs(tree.classes or { }) do
		local ascendancies = json.array({ })
		for _, ascendancy in pairs(class.classes or class.ascendancies or { }) do
			ascendancies[#ascendancies + 1] = { name = ascendancy.name or ascendancy.id, art = art(ascendancy.background) }
		end
		-- The centre as PoB draws it: portrait, a glow turned towards the start node, the frame.
		local bg = class.background or { }
		local glow = art(class.background, "BGTreeActive", bg.active and bg.active.width)
		local start = class.startNodeId and tree.nodes[class.startNodeId]
		if glow ~= json.null and start and start.x then
			glow.angle = math.pi / 2 + math.atan2(start.y - glow.y, start.x - glow.x)
		end
		classes[#classes + 1] = {
			id = id, name = class.name, art = art(class.background), ascendancies = ascendancies,
			glow = glow, frame = art(class.background, "BGTree", bg.bg and bg.bg.width),
		}
	end
	return {
		version = build.spec.treeVersion, nodes = nodes, links = links, classes = classes,
		effects = effects, decorations = decorations,
	}
end

-- For each node id: is it known, already allocated, and the shortest path of nodes to
-- allocate to reach it from the current tree (PoB's own pathing, target included).
methods.node_paths = function(params)
	ensureBuildLoaded()
	local out = json.array({ })
	for _, raw in ipairs((params and params.ids) or { }) do
		local id = tonumber(raw)
		local node = id and build.spec.nodes[id]
		local entry = {
			id = id or json.null,
			known = node ~= nil,
			allocated = (node and node.alloc) and true or false,
			path = json.array({ }),
		}
		if node and not node.alloc and node.path then
			for _, step in ipairs(node.path) do entry.path[#entry.path + 1] = step.id end
		end
		entry.reachable = node ~= nil and (node.alloc == true or #entry.path > 0)
		out[#out + 1] = entry
	end
	return { nodes = out }
end

-- Measured candidates for a build analysis, all by PoB's own calculations: every notable or
-- keystone within reach (allocated with its path, then undone), what each support of the
-- main skill is worth and what each other valid support would add, and every quest reward
-- the build does not count. The caller reloads the build afterwards to restore it exactly.
local ANALYSED = {
	"CombinedDPS", "TotalDPS", "Life", "EnergyShield", "Mana", "Spirit", "TotalEHP", "Armour", "Evasion",
	"FireResist", "ColdResist", "LightningResist", "ChaosResist",
}

local function snapshot()
	local output, values = build.calcsTab.mainOutput, { }
	for _, key in ipairs(ANALYSED) do
		if type(output[key]) == "number" then values[key] = output[key] end
	end
	return values
end

local function gains(before, after)
	local delta = { }
	for key, value in pairs(after) do
		local was = before[key]
		if was and math.abs(value - was) >= 0.05 then
			delta[key] = math.floor((value - was) * 10 + 0.5) / 10
		end
	end
	return delta
end

methods.analyze_build = function(params)
	ensureBuildLoaded()
	params = params or { }
	local maxCost = tonumber(params.maxCost) or 8
	local limit = tonumber(params.limit) or 40
	local spec = build.spec
	refreshBuild()
	local base = snapshot()

	local candidates = { }
	for _, node in pairs(spec.nodes) do
		if not node.alloc and node.path and #node.path > 0 and #node.path <= maxCost
			and (node.type == "Notable" or node.type == "Keystone") and not node.ascendancyName
			and not node.isQuestReward then
			candidates[#candidates + 1] = node
		end
	end
	table.sort(candidates, function(a, b) return #a.path < #b.path end)
	local passives = json.array({ })
	for i = 1, math.min(limit, #candidates) do
		local node = candidates[i]
		local cost = #node.path
		local before = { }
		for id in pairs(spec.allocNodes) do before[id] = true end
		local measured = pcall(function()
			spec:AllocNode(node)
			refreshBuild()
		end)
		if measured then
			passives[#passives + 1] = {
				id = node.id, name = node.dn, type = node.type, cost = cost,
				stats = lines(node.sd), gains = gains(base, snapshot()),
			}
		end
		-- Undo: only allocated nodes count, so clearing the new ones restores the stats.
		for id, allocated in pairs(spec.allocNodes) do
			if not before[id] then
				allocated.alloc = false
				allocated.allocMode = 0
				spec.allocNodes[id] = nil
			end
		end
		spec:BuildAllDependsAndPaths()
	end
	refreshBuild()

	local current, additions = json.array({ }), json.array({ })
	local group = build.skillsTab.socketGroupList[build.mainSocketGroup or 0]
	local level = build.characterLevel or 100
	if group then
		for index, gem in ipairs(group.gemList) do
			local effect = gem.gemData and gem.gemData.grantedEffect
			if effect and effect.support and gem.enabled ~= false then
				gem.enabled = false
				build.skillsTab:ProcessSocketGroup(group)
				if pcall(refreshBuild) then
					current[#current + 1] = { index = index, name = gem.gemData.name, gains = gains(base, snapshot()) }
				end
				gem.enabled = true
				build.skillsTab:ProcessSocketGroup(group)
			end
		end
		refreshBuild()
		local active = group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
		local present = { }
		for _, gem in ipairs(group.gemList) do
			if gem.gemData then present[gem.gemData.name] = true end
		end
		for gemId, gemData in pairs(build.data.gems) do
			local effect = gemData.grantedEffect
			local first = effect and effect.levels and effect.levels[1]
			local required = first and first.levelRequirement or 0
			if active and effect and effect.support and not present[gemData.name] and required <= level then
				local ok, fits = pcall(calcLib.canGrantedEffectSupportActiveSkill, effect, active)
				if ok and fits then
					table.insert(group.gemList, newGem(gemId, 1))
					local measured = pcall(function()
						build.skillsTab:ProcessSocketGroup(group)
						refreshBuild()
					end)
					local delta = measured and gains(base, snapshot()) or { }
					table.remove(group.gemList)
					build.skillsTab:ProcessSocketGroup(group)
					if next(delta) then
						additions[#additions + 1] = {
							gemId = gemId, name = gemData.name, gains = delta,
							lineage = (gemData.tags and gemData.tags.lineage) and true or false,
						}
					end
				end
			end
		end
		refreshBuild()
	end

	local quests, questsError = json.array({ }), nil
	local configTab = build.configTab
	local input = activeConfigSet().input
	local rewards, questNodes = questSource()
	for _, quest in ipairs(rewards or { }) do
		if quest.useConfig ~= false then
			local key = "quest" .. quest.Description .. quest.Area .. quest.Info
			local was = input[key]
			local taken = quest.Stat and was ~= false or (not quest.Stat and was and was ~= "None")
			if not taken then
				for _, value in ipairs(quest.Stat and { true } or quest.Options or { }) do
					input[key] = value
					local measured = pcall(function()
						configTab:BuildModList()
						refreshBuild()
					end)
					if measured then
						quests[#quests + 1] = {
							chapter = quest.Description, quest = quest.Info, var = key,
							option = value == true and json.null or value, gains = gains(base, snapshot()),
						}
					end
				end
				input[key] = was
				configTab:BuildModList()
			end
		end
	end
	for _, questNode in ipairs(questNodes or { }) do
		local node = spec.nodes[questNode.id]
		if node and not node.alloc then
			local options = choiceOptions(node.id)
			for _, option in ipairs(#options > 0 and options or { json.null }) do
				local before = { }
				for id in pairs(spec.allocNodes) do before[id] = true end
				local measured = pcall(function()
					spec:AllocNode(node)
					if option ~= json.null then spec:SwitchVariantNode(node.id, option.effectId) end
					refreshBuild()
				end)
				if measured then
					quests[#quests + 1] = {
						nodeId = node.id, quest = questNode.dn, option = option, gains = gains(base, snapshot()),
					}
				end
				for id, allocated in pairs(spec.allocNodes) do
					if not before[id] then spec:DeallocSingleNode(allocated) end
				end
				spec:BuildAllDependsAndPaths()
			end
		end
	end
	if not rewards and not questNodes then
		quests, questsError = json.null, NO_QUESTS_ERROR
	end
	refreshBuild()

	return {
		base = base, passives = passives, quests = quests, questsError = questsError,
		mainSkill = { current = current, additions = additions },
		skills = methods.skills_report(base),
		candidatesBeyondLimit = math.max(0, #candidates - limit),
	}
end

-- --- Skills: what each one does, what others would do, and arbitrary changes ---

local function dpsKey()
	local output = build.calcsTab.mainOutput
	return type(output.CombinedDPS) == "number" and "CombinedDPS" or "TotalDPS"
end

-- Highest level of a gem the character can use (its level requirement), or nil.
local function gemLevelFor(gemData)
	local levels = gemData.grantedEffect and gemData.grantedEffect.levels
	if not levels then return nil end
	local best
	for level, info in pairs(levels) do
		if (info.levelRequirement or 0) <= (build.characterLevel or 100) and (not best or level > best) then
			best = level
		end
	end
	return best
end

-- A gem by exact gemId, else by exact name, else by a partial name that fits one name only.
-- Variants granted by uniques, items or the tree are reached by their gemId alone. When a
-- support and a skill share a name, `support` says which one is meant.
local function findGem(name, support)
	if build.data.gems[name] then return name, build.data.gems[name] end
	local wanted = tostring(name or ""):lower()
	if wanted == "" then return end
	local exact, partial = { }, { }
	for gemId, gemData in pairs(build.data.gems) do
		local effect = gemData.grantedEffect
		local own = (gemData.name or ""):lower()
		if effect and not effect.fromItem and not effect.fromTree and own:find(wanted, 1, true) then
			local matches = own == wanted and exact or partial
			matches[#matches + 1] = { gemId = gemId, name = gemData.name, support = effect.support and true or false }
		end
	end
	local matches = #exact > 0 and exact or partial
	table.sort(matches, function(a, b)
		if (a.support == support) ~= (b.support == support) then return a.support == support end
		return byName(a, b)
	end)
	if #matches == 0 then return end
	if #exact == 0 then
		local names, seen = { }, { }
		for _, match in ipairs(matches) do
			if not seen[match.name] then
				seen[match.name] = true
				names[#names + 1] = match.name
			end
		end
		if #names > 1 then
			table.sort(names)
			error("ambiguous gem " .. tostring(name) .. ": " .. table.concat(names, ", ", 1, math.min(#names, 5)), 0)
		end
	end
	return matches[1].gemId, build.data.gems[matches[1].gemId]
end

local function findGroup(ref)
	local list = build.skillsTab.socketGroupList
	if tonumber(ref) then return list[tonumber(ref)], tonumber(ref) end
	local wanted = tostring(ref or ""):lower()
	for index, group in ipairs(list) do
		local gem = activeGemOf(group)
		if gem and gem.gemData and gem.gemData.name:lower() == wanted then return group, index end
	end
end

-- By id, by the displayed name (before or after a choice) or by the name of an option of a
-- choice node; in the last case the option is returned too.
local function findNode(ref)
	if tonumber(ref) then return build.spec.nodes[tonumber(ref)] end
	local wanted = tostring(ref or ""):lower()
	local found, chosen, chosenId
	for id, node in pairs(build.spec.nodes) do
		local treeNode = build.spec.tree.nodes[id] or node
		if not node.ascendancyName
			and ((node.dn or ""):lower() == wanted or (treeNode.dn or ""):lower() == wanted) then
			if node.type == "Notable" or node.type == "Keystone" then return node end
			found = found or node
		end
		for _, option in ipairs(choiceOptions(id)) do
			if option.name:lower() == wanted and (not chosen or id < chosen.id) then
				chosen, chosenId = node, option.effectId
			end
		end
	end
	if found then return found end
	return chosen, chosenId
end

-- Every skill group with an active gem: its DPS as the main skill, and (for the others) what
-- the build loses without it -- a curse, buff or aura shows up there; nothing at all means it
-- does nothing PoB can measure.
methods.skills_report = function(base)
	ensureBuildLoaded()
	base = base or snapshot()
	local key = dpsKey()
	local main = build.mainSocketGroup
	local report = json.array({ })
	for index, group in ipairs(build.skillsTab.socketGroupList) do
		local gem = activeGemOf(group)
		if gem and group.enabled ~= false then
			local entry = { group = index, name = gem.gemData.name, level = gem.level, isMain = index == main, slot = group.slot or json.null }
			build.mainSocketGroup = index
			local measured = pcall(function()
				refreshBuild()
				entry.dpsAsMain = math.floor((build.calcsTab.mainOutput[key] or 0) * 10 + 0.5) / 10
			end)
			build.mainSocketGroup = main
			if measured and index ~= main then
				group.enabled = false
				measured = pcall(function()
					refreshBuild()
					entry.lossWithout = gains(snapshot(), base)
					entry.noMeasurableEffect = next(entry.lossWithout) == nil
				end)
				group.enabled = true
			end
			refreshBuild()
			if measured then report[#report + 1] = entry end
		end
	end
	build.mainSocketGroup = main
	refreshBuild()
	return report
end

-- Every active skill gem the character can use, alone in a new group made the main skill:
-- its DPS, beside the current main skill's DPS without its supports (a fair comparison).
methods.compare_skills = function(params)
	-- os.time is wall clock (whole seconds), unlike os.clock.
	local started = os.time()
	ensureBuildLoaded()
	local maxSeconds = tonumber(params and params.maxSeconds) or 240
	local limit = tonumber(params and params.limit) or 15
	local key = dpsKey()
	local list = build.skillsTab.socketGroupList
	local main = build.mainSocketGroup
	local mainGroup = list[main]
	local present, currentName, bare, mainTags = { }, json.null, json.null, { }
	for _, group in ipairs(list) do
		for _, gem in ipairs(group.gemList or { }) do
			if gem.gemData then present[gem.gemData.name] = true end
		end
	end
	if mainGroup then
		local active = activeGemOf(mainGroup)
		currentName = active and active.gemData.name or json.null
		mainTags = active and active.gemData.tags or { }
		local disabled = { }
		for _, gem in ipairs(mainGroup.gemList) do
			local effect = gem.gemData and gem.gemData.grantedEffect
			if effect and effect.support and gem.enabled ~= false then
				gem.enabled = false
				disabled[#disabled + 1] = gem
			end
		end
		build.skillsTab:ProcessSocketGroup(mainGroup)
		if pcall(refreshBuild) then bare = build.calcsTab.mainOutput[key] or 0 end
		for _, gem in ipairs(disabled) do gem.enabled = true end
		build.skillsTab:ProcessSocketGroup(mainGroup)
	end
	-- Skills closest to the main one come first, so a partial run has measured those.
	local candidates = { }
	for gemId, gemData in pairs(build.data.gems) do
		local effect = gemData.grantedEffect
		local level = effect and not effect.support and not present[gemData.name] and gemLevelFor(gemData)
		if level then
			local shared = 0
			for tag in pairs(gemData.tags or { }) do
				if mainTags[tag] then shared = shared + 1 end
			end
			candidates[#candidates + 1] = { gemId = gemId, gemData = gemData, name = gemData.name, level = level, shared = shared }
		end
	end
	table.sort(candidates, function(a, b)
		if a.shared ~= b.shared then return a.shared > b.shared end
		return byName(a, b)
	end)
	local results, measured = { }, 0
	for _, candidate in ipairs(candidates) do
		if os.difftime(os.time(), started) >= maxSeconds then break end
		local gemId, gemData, level = candidate.gemId, candidate.gemData, candidate.level
		local group = { label = "", enabled = true, gemList = { newGem(gemId, level) } }
		table.insert(list, group)
		build.mainSocketGroup = #list
		local ok = pcall(function()
			build.skillsTab:ProcessSocketGroup(group)
			refreshBuild()
		end)
		local dps = ok and build.calcsTab.mainOutput[key] or 0
		-- By identity: the frame may append granted groups after ours, and removing the last
		-- one would leave ours in the build, making every later frame slower.
		for i = #list, 1, -1 do
			if list[i] == group then table.remove(list, i) end
		end
		build.mainSocketGroup = main
		measured = measured + 1
		if type(dps) == "number" and dps > 0 then
			-- Skills whose damage rests on something PoB assumes (corpses to detonate, a
			-- curse to pay off, a trigger, minions...) are told apart from direct ones.
			local tags = gemData.tags or { }
			results[#results + 1] = {
				gemId = gemId, name = gemData.name, level = level, tags = gemData.tagString or json.null,
				dps = math.floor(dps * 10 + 0.5) / 10,
				conditional = (tags.detonator or tags.payoff or tags.trigger or tags.conditional
					or tags.meta or tags.minion) and true or false,
			}
		end
	end
	refreshBuild()
	table.sort(results, function(a, b)
		if a.dps ~= b.dps then return a.dps > b.dps end
		return byName(a, b)
	end)
	local direct, conditional, seen = json.array({ }), json.array({ }), { }
	for _, result in ipairs(results) do
		if not seen[result.name] then
			seen[result.name] = true
			local into = result.conditional and conditional or direct
			if #into < (result.conditional and 5 or limit) then into[#into + 1] = result end
		end
	end
	local note = "Each skill alone, without supports, at the highest level the character allows. "
		.. "conditionalCandidates rest on conditions PoB assumes met (corpses, curses, triggers, minions): "
		.. "check them before advising."
	if measured < #candidates then
		note = note .. (" PARTIAL: the time limit of %d seconds was reached and %d of %d skills were left out.")
			:format(maxSeconds, #candidates - measured, #candidates)
	end
	return {
		dpsKey = key, currentMain = currentName,
		currentMainWithoutSupports = type(bare) == "number" and math.floor(bare * 10 + 0.5) / 10 or bare,
		candidates = direct, conditionalCandidates = conditional,
		measured = measured, total = #candidates, complete = measured == #candidates, note = note,
	}
end

-- One change, on the build as loaded (the caller reloads the original between changes):
-- passive / remove_passive {node}, support {gem, group?, replace?}, skill {gem, supports?}
-- (a new group made the main skill), remove_skill {group}, main_skill {group},
-- item {text}, config {var, value}.
methods.apply_change = function(params)
	ensureBuildLoaded()
	local change = (params and params.change) or { }
	local kind = change.type
	local spec = build.spec
	if kind == "passive" or kind == "remove_passive" then
		local node, namedOption = findNode(change.node)
		if not node then error("unknown passive " .. tostring(change.node), 0) end
		local chosen
		if kind == "passive" then
			chosen = allocPassive(node, optional(change.option) or namedOption)
		else
			-- the chosen option's name is the node's displayed name, so this is another option
			if namedOption then error(tostring(change.node) .. " is not the chosen option of " .. node.dn, 0) end
			if not node.alloc then error(node.dn .. " is not allocated", 0) end
			spec:DeallocNode(node)
			refreshBuild()
		end
		local points = pointsState()
		return { applied = kind .. " " .. node.dn, chosen = chosen, points = points, warning = budgetWarning(points) }
	elseif kind == "support" or kind == "skill" then
		local gemId, gemData = findGem(change.gem, kind == "support")
		if not gemId then error("unknown gem " .. tostring(change.gem), 0) end
		local level = gemLevelFor(gemData) or 1
		local instance = newGem(gemId, level)
		local list = build.skillsTab.socketGroupList
		if kind == "skill" then
			local group = { label = "", enabled = true, slot = groupSlot(change.slot), gemList = { instance } }
			for _, support in ipairs(change.supports or { }) do
				local supportId, supportData = findGem(support, true)
				if not supportId then error("unknown gem " .. tostring(support), 0) end
				table.insert(group.gemList, newGem(supportId, gemLevelFor(supportData) or 1))
			end
			table.insert(list, group)
			build.mainSocketGroup = #list
			build.skillsTab:ProcessSocketGroup(group)
		else
			local group = change.group and findGroup(change.group) or list[build.mainSocketGroup]
			if not group then error("unknown skill group " .. tostring(change.group), 0) end
			local replaced = false
			if change.replace then
				for index, gem in ipairs(group.gemList) do
					if gem.gemData and gem.gemData.name:lower() == tostring(change.replace):lower() then
						group.gemList[index] = instance
						replaced = true
					end
				end
				if not replaced then error("no gem " .. tostring(change.replace) .. " in that group", 0) end
			else
				table.insert(group.gemList, instance)
			end
			build.skillsTab:ProcessSocketGroup(group)
		end
		refreshBuild()
		return { applied = kind .. " " .. gemData.name .. " level " .. level }
	elseif kind == "remove_skill" or kind == "main_skill" then
		local group, index = findGroup(change.group)
		if not group then error("unknown skill group " .. tostring(change.group), 0) end
		if kind == "main_skill" then
			build.mainSocketGroup = index
		else
			if index == build.mainSocketGroup then
				local other
				for otherIndex, otherGroup in ipairs(build.skillsTab.socketGroupList) do
					local gem = activeGemOf(otherGroup)
					if otherIndex ~= index and otherGroup.enabled ~= false and gem and gem.enabled ~= false then
						other = otherIndex
						break
					end
				end
				if not other then
					error("cannot remove the main skill: no other enabled group has an active skill", 0)
				end
				build.mainSocketGroup = other
			end
			group.enabled = false
		end
		refreshBuild()
		return { applied = kind .. " " .. tostring(change.group) }
	elseif kind == "item" then
		local equipped = methods.equip_item_raw({ text = change.text, slot = change.slot })
		return {
			applied = "item", slot = equipped.slot, itemName = equipped.itemName,
			unrecognisedMods = equipped.unrecognisedMods,
		}
	elseif kind == "config" then
		setConfigValue(change.var, change.value)
		return { applied = "config " .. tostring(change.var) }
	end
	error("unknown change type " .. tostring(kind), 0)
end

-- A build can hold several named gear sets (PoB's item-set dropdown) and switch
-- between them; itemsTab.slots always reflects whichever one is active, so
-- list_slots/equip_item_raw/unequip_item already operate on the active set with
-- no changes needed once it's switched here.

methods.list_item_sets = function()
	ensureBuildLoaded()
	local sets = json.array({ })
	for _, id in ipairs(build.itemsTab.itemSetOrderList) do
		local set = build.itemsTab.itemSets[id]
		sets[#sets + 1] = {
			id = id,
			title = set.title or "Default",
			active = (id == build.itemsTab.activeItemSetId),
		}
	end
	return { itemSets = sets, activeItemSet = build.itemsTab.activeItemSetId }
end

methods.select_item_set = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id is required", 0) end
	if not build.itemsTab.itemSets[id] then error("unknown item set id " .. tostring(params.id), 0) end
	build.itemsTab:SetActiveItemSet(id)
	refreshBuild()
	return { ok = true }
end

methods.create_item_set = function(params)
	ensureBuildLoaded()
	local newSet = build.itemsTab:NewItemSet(nil, (params and params.title) or "New Set")
	if not params or params.activate ~= false then
		build.itemsTab:SetActiveItemSet(newSet.id)
	end
	refreshBuild()
	return { ok = true, id = newSet.id }
end

methods.copy_item_set = function(params)
	ensureBuildLoaded()
	local sourceId = tonumber(params and params.sourceId) or build.itemsTab.activeItemSetId
	if not build.itemsTab.itemSets[sourceId] then error("unknown item set id " .. tostring(sourceId), 0) end
	local newSet = build.itemsTab:CopyItemSet(sourceId, params and params.title)
	if not params or params.activate ~= false then
		build.itemsTab:SetActiveItemSet(newSet.id)
	end
	refreshBuild()
	return { ok = true, id = newSet.id }
end

methods.rename_item_set = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id is required", 0) end
	if not build.itemsTab.itemSets[id] then error("unknown item set id " .. tostring(params.id), 0) end
	if not params.title then error("params.title is required", 0) end
	build.itemsTab:RenameItemSet(id, params.title)
	return { ok = true }
end

methods.delete_item_set = function(params)
	ensureBuildLoaded()
	local id = tonumber(params and params.id)
	if not id then error("params.id is required", 0) end
	if not build.itemsTab.itemSets[id] then error("unknown item set id " .. tostring(params.id), 0) end
	if #build.itemsTab.itemSetOrderList <= 1 then error("cannot delete the only remaining item set", 0) end
	local orderIndex
	for i, sid in ipairs(build.itemsTab.itemSetOrderList) do
		if sid == id then
			orderIndex = i
			break
		end
	end
	build.itemsTab:DeleteItemSet(id, orderIndex)
	-- SetActiveItemSet falls back to itemSetOrderList[1] on its own if the id we just
	-- deleted was the active one, so this is safe to call unconditionally.
	build.itemsTab:SetActiveItemSet(build.itemsTab.activeItemSetId)
	refreshBuild()
	return { ok = true }
end

local function unrecognisedMods(item)
	local out = json.array({ })
	for _, modList in ipairs({ item.enchantModLines or { }, item.runeModLines or { },
		item.implicitModLines or { }, item.explicitModLines or { } }) do
		for _, modLine in ipairs(modList) do
			if modLine.extra and item:CheckModLineVariant(modLine) then out[#out + 1] = modLine.line end
		end
	end
	return out
end

methods.equip_item_raw = function(params)
	ensureBuildLoaded()
	if not params or not params.text then error("params.text (raw item text) is required", 0) end
	local parsed, item = pcall(construct, "Item", params.text)
	local why = parsed and "" or (": " .. tostring(item))
	if parsed and item.base then
		local rebuilt, err = pcall(item.BuildAndParseRaw, item)
		parsed, why = rebuilt, rebuilt and "" or (": " .. tostring(err))
	end
	if not parsed or type(item) ~= "table" or not item.base then
		error("could not parse item text (unrecognised base type or format" .. why .. ")", 0)
	end
	local itemsTab = build.itemsTab
	local slotName = optional(params.slot)
	if slotName and not itemsTab.slots[slotName] then
		error("unknown slot " .. tostring(slotName), 0)
	end
	-- A jewel socket counts only when its tree node is allocated, and a jewel goes only into one.
	local function closedSocket(slot)
		return slot.nodeId and not build.spec.allocNodes[slot.nodeId]
	end
	local function usable(slot)
		if item.type == "Jewel" and not slot.nodeId then return false end
		return not closedSocket(slot) and not hiddenSlot(slot) and itemsTab:IsItemValidForSlot(item, slot.slotName)
	end
	local validSlots, emptySlot = { }, nil
	local weaponSet = itemsTab.activeItemSet.weaponSet or 1
	for _, slot in ipairs(itemsTab.orderedSlots) do
		if usable(slot) then
			validSlots[#validSlots + 1] = slot.slotName
			-- the swap weapon set does not count in the stats: never picked as "the empty slot"
			local inactive = slot.weaponSet and slot.weaponSet ~= weaponSet
			if not emptySlot and not inactive and (slot.selItemId or 0) == 0 then emptySlot = slot.slotName end
		end
	end
	if slotName and closedSocket(itemsTab.slots[slotName]) then
		error(slotName .. " is an unallocated jewel socket; allocate its node first", 0)
	end
	if item.type == "Charm" and charmLimit() == 0 then
		error("the belt gives no charm slot", 0)
	end
	if slotName and not usable(itemsTab.slots[slotName]) then
		error(item.name .. " cannot go in " .. slotName .. "; valid slots: " .. table.concat(validSlots, ", "), 0)
	end
	slotName = slotName or emptySlot or validSlots[1]
	if not slotName or not itemsTab.slots[slotName] then
		error(item.type == "Jewel" and "no allocated jewel socket for this jewel; allocate one first"
			or "no compatible slot found for this item; pass params.slot explicitly", 0)
	end
	itemsTab:AddItem(item, true)
	itemsTab.slots[slotName]:SetSelItemId(item.id)
	refreshBuild()
	return { ok = true, itemId = item.id, slot = slotName, itemName = item.name, unrecognisedMods = unrecognisedMods(item) }
end

methods.unequip_item = function(params)
	ensureBuildLoaded()
	if not params or not params.slot then error("params.slot is required", 0) end
	local slot = build.itemsTab.slots[params.slot]
	if not slot then error("unknown slot " .. tostring(params.slot), 0) end
	slot:SetSelItemId(0)
	refreshBuild()
	return { ok = true }
end

methods.get_skills = function()
	ensureBuildLoaded()
	local groups = json.array({ })
	for i, group in ipairs(build.skillsTab.socketGroupList) do
		local gems = json.array({ })
		for gi, gem in ipairs(group.gemList) do
			local parts, part = partsOf(gem)
			gems[#gems + 1] = {
				parts = parts,
				part = part,
				index = gi,
				nameSpec = gem.nameSpec or json.null,
				gemId = gem.gemId or json.null,
				skillId = gem.skillId or json.null,
				level = gem.level or json.null,
				quality = gem.quality or json.null,
				enabled = gem.enabled ~= false,
			}
		end
		groups[#groups + 1] = {
			index = i,
			label = group.label or json.null,
			enabled = group.enabled ~= false,
			slot = group.slot or json.null,
			gems = gems,
			isMainSkill = (build.mainSocketGroup == i),
		}
	end
	return { socketGroups = groups, mainSocketGroup = build.mainSocketGroup or json.null }
end

methods.add_socket_group = function(params)
	ensureBuildLoaded()
	local newGroup = {
		label = (params and params.label) or "",
		enabled = true,
		gemList = { },
	}
	newGroup.slot = groupSlot(params and params.slot)
	table.insert(build.skillsTab.socketGroupList, newGroup)
	if not build.mainSocketGroup or build.mainSocketGroup == 0 then
		build.mainSocketGroup = #build.skillsTab.socketGroupList
	end
	refreshBuild()
	return { ok = true, groupIndex = #build.skillsTab.socketGroupList }
end

-- Selects the part (index or label) of the group's main skill.
local function choosePart(group, wanted)
	local skill = mainActiveSkill(group)
	if not skill then error("this group has no active skill", 0) end
	local effect = skill.activeEffect.grantedEffect
	local sets = effect.statSets or { }
	if #sets < 2 then error(effect.name .. " has only one part", 0) end
	local labels = { }
	for index, set in ipairs(sets) do
		if index == tonumber(wanted) or partLabel(set, index):lower() == tostring(wanted):lower() then
			local gem = skill.activeEffect.srcInstance
			gem.statSet = gem.statSet or { }
			gem.statSet[effect.id] = index
			return
		end
		labels[#labels + 1] = index .. " " .. partLabel(set, index)
	end
	error("unknown part " .. tostring(wanted) .. " of " .. effect.name .. "; parts: " .. table.concat(labels, ", "), 0)
end

methods.set_main_skill = function(params)
	ensureBuildLoaded()
	local index = tonumber(params and params.index)
	if not index then error("params.index is required", 0) end
	local group = requireGroup(params.index)
	local previous = build.mainSocketGroup
	build.mainSocketGroup = index
	refreshBuild()
	local part = optional(params.part)
	if part ~= nil then
		local ok, err = pcall(choosePart, group, part)
		if not ok then build.mainSocketGroup = previous end
		refreshBuild()
		if not ok then error(err, 0) end
	end
	return { ok = true }
end

local function wholeNumber(name, value, minimum)
	local number = tonumber(value)
	if not number or number % 1 ~= 0 or number < minimum then
		error("invalid " .. name .. " " .. tostring(value) .. "; expected a whole number of at least " .. minimum, 0)
	end
	return number
end

methods.set_gem = function(params)
	ensureBuildLoaded()
	if not params or not params.groupIndex or not params.gemIndex then
		error("params.groupIndex and params.gemIndex are required", 0)
	end
	local group = requireGroup(params.groupIndex)
	local gem = group.gemList[tonumber(params.gemIndex)]
	if not gem then error("unknown gem index " .. tostring(params.gemIndex), 0) end
	local level = params.level ~= nil and wholeNumber("level", params.level, 1)
	local quality = params.quality ~= nil and wholeNumber("quality", params.quality, 0)
	if level then gem.level = level end
	if quality then gem.quality = quality end
	if params.enabled ~= nil then gem.enabled = params.enabled end
	build.skillsTab:ProcessSocketGroup(group)
	refreshBuild()
	return { ok = true }
end

methods.add_gem = function(params)
	ensureBuildLoaded()
	if not params or not params.groupIndex or not (params.gemId or params.skillId) then
		error("params.groupIndex and params.gemId (or params.skillId) are required", 0)
	end
	local group = requireGroup(params.groupIndex)
	if params.gemId and not build.data.gems[params.gemId] then
		error("unknown gemId " .. tostring(params.gemId), 0)
	end
	if params.skillId and not build.data.skills[params.skillId] then
		error("unknown skillId " .. tostring(params.skillId), 0)
	end
	local gemInstance = newGem(params.gemId,
		params.level == nil and 1 or wholeNumber("level", params.level, 1),
		params.quality == nil and 0 or wholeNumber("quality", params.quality, 0))
	gemInstance.nameSpec = params.nameSpec or ""
	gemInstance.skillId = params.skillId
	table.insert(group.gemList, gemInstance)
	build.skillsTab:ProcessSocketGroup(group)
	refreshBuild()
	return { ok = true, gemIndex = #group.gemList }
end

methods.remove_gem = function(params)
	ensureBuildLoaded()
	if not params or not params.groupIndex or not params.gemIndex then
		error("params.groupIndex and params.gemIndex are required", 0)
	end
	local group = requireGroup(params.groupIndex)
	if not group.gemList[tonumber(params.gemIndex)] then
		error("unknown gem index " .. tostring(params.gemIndex), 0)
	end
	table.remove(group.gemList, tonumber(params.gemIndex))
	build.skillsTab:ProcessSocketGroup(group)
	refreshBuild()
	return { ok = true }
end

methods.list_valid_supports = function(params)
	ensureBuildLoaded()
	if not params or not params.groupIndex then
		error("params.groupIndex is required", 0)
	end
	local group = requireGroup(params.groupIndex)
	local activeSkill = group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
	local results = json.array({ })
	if not activeSkill then
		return { supports = results, note = "could not resolve an active skill for this group" }
	end
	for gemId, gemData in pairs(build.data.gems) do
		if gemData.grantedEffect and gemData.grantedEffect.support then
			local ok, supports = pcall(calcLib.canGrantedEffectSupportActiveSkill, gemData.grantedEffect, activeSkill)
			if ok and supports then
				results[#results + 1] = { gemId = gemId, name = gemData.name or gemId }
			end
		end
	end
	table.sort(results, byName)
	return { supports = results }
end

-- Bundled unique items by primary slot, built on the first request (data.uniques does not
-- change during a session, and parsing every raw item text is comparatively expensive).
local uniquesBySlot
local function getUniquesForSlot(slotName)
	if not uniquesBySlot then
		uniquesBySlot = { }
		for _, list in pairs(data.uniques) do
			for _, raw in ipairs(list) do
				pcall(function()
					local item = construct("Item", raw)
					item:BuildAndParseRaw()
					if item.base then
						local primarySlot = item:GetPrimarySlot()
						uniquesBySlot[primarySlot] = uniquesBySlot[primarySlot] or { }
						table.insert(uniquesBySlot[primarySlot], { name = item.name, raw = raw })
					end
				end)
			end
		end
		for _, matches in pairs(uniquesBySlot) do table.sort(matches, byName) end
	end
	return uniquesBySlot[slotName] or { }
end

methods.list_uniques_for_slot = function(params)
	ensureBuildLoaded()
	if not params or not params.slot then error("params.slot is required", 0) end
	local matches = getUniquesForSlot(params.slot)
	local limit = tonumber(params.limit) or 60
	local out = json.array({ })
	for i = 1, math.min(limit, #matches) do
		out[i] = { name = matches[i].name, raw = matches[i].raw }
	end
	return { items = out, total = #matches }
end

methods.list_config_options = function()
	local varList = LoadModule("Modules/ConfigOptions")
	local options = json.array({ })
	for _, opt in ipairs(varList) do
		if opt.var then -- skip section-header entries, which carry no var/label/type
			local entry = { var = opt.var, label = opt.label, type = opt.type }
			if opt.list then
				local list = json.array({ })
				for _, e in ipairs(opt.list) do
					list[#list + 1] = { val = tostring(e.val), label = e.label }
				end
				entry.list = list
			end
			options[#options + 1] = entry
		end
	end
	return { options = options }
end

methods.get_config = function()
	ensureBuildLoaded()
	local configTab = build.configTab
	local input = configTab.configSets[configTab.activeConfigSetId].input
	local config = { }
	for key, value in pairs(input) do
		if isScalar(value) then
			config[key] = value
		end
	end
	local customMods = { }
	for _, block in ipairs(activeConfigSet().customModsList or { }) do
		if block.enabled ~= false and block.text and block.text ~= "" then
			customMods[#customMods + 1] = block.text
		end
	end
	if #customMods > 0 then config.customMods = table.concat(customMods, "\n") end
	return { config = config }
end

methods.set_config = function(params)
	ensureBuildLoaded()
	if not params or not params.var then error("params.var is required", 0) end
	local value = setConfigValue(params.var, params.value)
	if value == nil then value = json.null end
	return { ok = true, var = params.var, value = value }
end

methods.set_progress = function(params)
	ensureBuildLoaded()
	params = params or { }
	local act = tostring(optional(params.act)):lower()
	local number = tonumber(act)
	local stage
	if act == "endgame" then
		stage = "Endgame"
	elseif number and number % 1 == 0 and number >= 1 and number <= 6 then
		stage = "Act " .. number
	else
		error("invalid act " .. act .. "; expected 1 to 6 or \"endgame\"", 0)
	end
	local level = optional(params.level)
	if level ~= nil then
		level = tonumber(level)
		if not level or level % 1 ~= 0 or level < 1 or level > 100 then
			error("invalid level " .. tostring(params.level) .. "; expected 1 to 100", 0)
		end
	end
	local penalty
	for _, entry in ipairs(configOption("resistancePenalty").list) do
		if entry.label:sub(1, #stage) == stage then penalty = entry.val end
	end
	if penalty == nil then error("invalid act " .. act .. ": this PoB has no " .. stage .. " penalty", 0) end

	local input = activeConfigSet().input
	input.resistancePenalty = penalty
	input.enemyIsBoss = params.boss == true and "Boss" or "None"
	if level then
		build.characterLevel = level
		build.characterLevelAutoMode = false
		build.controls.characterLevel:SetText(level)
		build.controls.levelScalingButton.label = "Manual"
	end
	build.configTab:BuildModList()
	refreshBuild()
	return { ok = true, assumptions = assumptions() }
end

methods.sanity_check = function()
	ensureBuildLoaded()
	local output = build.calcsTab.mainOutput
	local warnings = json.array({ })
	local function warn(fmt, ...)
		warnings[#warnings + 1] = string.format(fmt, ...)
	end
	local _, stage = optionInUse("resistancePenalty")
	stage = tostring(stage)
	local campaign = stage:find("^Act ") ~= nil
	for _, res in ipairs({ "FireResist", "ColdResist", "LightningResist" }) do
		local value = output[res]
		if value and campaign and value < 0 then
			warn("%s is %.0f%%, negative in %s", res, value, stage)
		elseif value and not campaign and value < 75 then
			warn("%s is %.0f%%, below the 75%% cap in %s", res, value, stage)
		end
	end
	if output.ChaosResist and output.ChaosResist < 0 then
		warn("ChaosResist is %.0f%%, negative in %s", output.ChaosResist, stage)
	end
	if output.Life and (build.characterLevel or 1) >= 30 and output.Life < 500 then
		warn("Life is %.0f, which looks very low for character level %d", output.Life, build.characterLevel or 0)
	end
	if output.EnergyShield and output.EnergyShield > 0 and output.Life and output.Life < 200 and not output.ChaosInoculation then
		warn("Low-life/CI-style build detected without full Chaos Inoculation coverage; verify chaos damage handling")
	end
	return { warnings = warnings }
end

-- ===========================================================================
-- JSON-RPC stdio loop
-- ===========================================================================

pcall(function() io.stdout:setvbuf("no") end)

while true do
	local line = io.read("*l")
	if line == nil then
		break
	end
	if line ~= "" then
		local decodeOk, request = pcall(json.decode, line)
		if not decodeOk or type(request) ~= "table" then
			writeFrame({ id = json.null, error = { message = "invalid JSON-RPC request: " .. tostring(request) } })
		else
			local id = request.id
			if id == nil then id = json.null end
			local method = methods[request.method]
			if not method then
				writeFrame({ id = id, error = { message = "unknown method: " .. tostring(request.method) } })
			else
				local callOk, result = pcall(method, request.params)
				if callOk then
					writeFrame({ id = id, result = result })
				else
					writeFrame({ id = id, error = { message = tostring(result) } })
				end
			end
		end
	end
end
