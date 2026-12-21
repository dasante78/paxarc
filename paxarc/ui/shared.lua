-- One Redis operation per transition. Every key has the same service hash tag.
local op, policy, mode, threshold, scope, group, action, handle, run = unpack(ARGV)
threshold = tonumber(threshold)
local clock = redis.call("TIME")
local now = tonumber(clock[1])*1000 + math.floor(tonumber(clock[2])/1000)
local result = {ok=true}
local current = redis.call("GET", KEYS[1])
if current and current ~= policy then return redis.error_reply("Paxarc policy mismatch") end
redis.call("SET", KEYS[1], policy, "PX", 301000)

-- Bounded tables use an expiry index paired with a hash. Reads never renew entries.
local function forget(i, key)
  redis.call("ZREM", KEYS[i+1], key)
  redis.call("HDEL", KEYS[i], key)
end
local function get(i, key)
  local expiry = redis.call("ZSCORE", KEYS[i+1], key)
  if not expiry then return nil end
  if tonumber(expiry) <= now then forget(i,key) return nil end
  return cjson.decode(redis.call("HGET", KEYS[i], key))
end
local function put(i, key, entry, ttl, limit, replace)
  local expired = redis.call("ZRANGEBYSCORE", KEYS[i+1], "-inf", now, "LIMIT", 0, 16)
  for _, id in ipairs(expired) do forget(i,id) end
  if redis.call("ZCARD",KEYS[i+1]) >= limit and not redis.call("ZSCORE",KEYS[i+1],key) then
    if not replace then return false end
    forget(i,redis.call("ZRANGE",KEYS[i+1],0,0)[1])
  end
  redis.call("HSET", KEYS[i],key,cjson.encode(entry))
  redis.call("ZADD", KEYS[i+1],now+ttl,key)
  redis.call("PEXPIRE",KEYS[i],ttl)
  redis.call("PEXPIRE",KEYS[i+1],ttl)
  return true
end
local function update(i,key,entry)
  redis.call("HSET",KEYS[i],key,cjson.encode(entry))
end
local function count(seen)
  local keys = {}
  for label, at in pairs(seen) do
    if at <= now-60000 then seen[label]=nil else table.insert(keys,label) end
  end
  return keys
end
local function observe(job)
  if scope == "" or get(7,scope) then return end
  local entry = get(5,scope) or {seen={}}
  if job then entry.run=job entry.at=now else entry.seen[action]=now end
  if #count(entry.seen) < threshold or not entry.at or entry.at <= now-60000 then
    put(5,scope,entry,60000,1024,true)
    return
  end
  forget(5,scope)
  result.match = entry.run
  result.event = mode == "enforce" and "start" or "observe"
  if not put(7,scope,{run=entry.run},300000,512,false) then result.event="capacity" end
end

if op == "denied" then
  if not get(11,group) then
    local seen = get(9,group) or {}
    seen[action]=now
    local labels = count(seen)
    if #labels >= threshold and put(11,group,{sent=true},60000,60,false) then
      table.sort(labels)
      result.actions=labels
      forget(9,group)
    else
      put(9,group,seen,60000,1024,true)
    end
  end
  observe(nil)
elseif op == "check" or op == "release" then
  local match = get(7,scope)
  result.active = match ~= nil
  if op == "release" then
    forget(5,scope)
    forget(7,scope)
    if match then result.event="release" result.match=match.run end
  elseif mode=="enforce" and match and not match.reported then
    match.reported = true
    update(7,scope,match)
    result.event="block"
    result.match=match.run
  end
elseif op == "start" then
  redis.call("ZREMRANGEBYSCORE",KEYS[2],"-inf",now-60000)
  if redis.call("ZCARD",KEYS[2]) >= 60 or
      not put(3,handle,{name=action,run=run,owner=scope,polls=0},120000,120,false) then
    result.state="busy"
  else
    redis.call("ZADD",KEYS[2],now,run)
    redis.call("PEXPIRE",KEYS[2],60000)
    result.state="queued"
    result.job_event="start"
    result.run=run
    result.name=action
  end
elseif op == "status" or op == "collect" then
  local job = get(3,handle)
  if not job then result.state="missing"
  elseif op == "collect" and job.polls < 2 then result.state="pending"
  else
    result.run=job.run
    result.name=job.name
    if op == "collect" then
      forget(3,handle)
      result.state="complete"
      result.job_event="collect"
      if scope ~= "" and job.owner == scope then observe(job.run) end
    else
      if job.polls < 2 then
        job.polls=job.polls+1
        result.job_event=job.polls==1 and "progress" or "ready"
        update(3,handle,job)
      end
      result.state=job.polls==1 and "packing" or "ready"
    end
  end
else
  return redis.error_reply("Unknown transition")
end
return cjson.encode(result)
