// Get MQTT config (allows obtaining the configured topic_prefix)
const mqttConfig = Shelly.getComponentConfig("MQTT");

// User config
const CONFIG = {
    switchId: 0,
    interval: 100, // 10 times per second = 100 ms
    topic: "/power", // topic suffix -> <prefix>/<device>/power
};

// Retrieve the configured topic prefix
const SHELLY_ID = mqttConfig.topic_prefix;

// Last sent power
let lastPower = null;

// High-frequency timer (100 ms)
let notifyTimer = Timer.set(CONFIG.interval, true, function () {
    // If no prefix, do nothing
    if (typeof SHELLY_ID === "undefined") return;

    // If MQTT not connected -> do nothing
    if (!MQTT.isConnected()) return;

    // Get switch status
    const res = Shelly.getComponentStatus("Switch:" + CONFIG.switchId);
    if (!res || typeof res.apower === "undefined") return;

    let p = res.apower;

    // If power hasn't changed -> do nothing
    if (p === lastPower) return;
    lastPower = p;

    // Build final topic
    let topic = SHELLY_ID + CONFIG.topic;

    // Publish power
    MQTT.publish(topic, JSON.stringify({ power: p }), 0, false);
});