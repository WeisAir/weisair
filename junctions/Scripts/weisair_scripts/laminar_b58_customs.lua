function cockpit_panel_lights_on()
	
	dataref("panel_lights_state", "laminar/b58/panel_light_toggle/switch_pos", "readonly")
	dataref("flood_lights_state", "laminar/b58/flood_light_toggle/switch_pos", "readonly")
	
	if (panel_lights_state == 1.0) then command_once("laminar/b58/lighting/panel_light_switch") end
	if (flood_lights_state == 1.0) then command_once("laminar/b58/lighting/flood_light_switch") end
	
	command_once("laminar/b58/lighting/flood_light_switch")
	command_once("laminar/b58/lighting/panel_light_switch")
	
end
create_command("WeisAIR/b58/lights/cockpit_panel_lights_on", "cockpit_panel_lights_on", "cockpit_panel_lights_on()", "", "")

function cockpit_panel_lights_off()
	
	dataref("panel_lights_state", "laminar/b58/panel_light_toggle/switch_pos", "readonly")
	dataref("flood_lights_state", "laminar/b58/flood_light_toggle/switch_pos", "readonly")
	
	if (panel_lights_state == 0.0) then command_once("laminar/b58/lighting/panel_light_switch") end
	if (flood_lights_state == 0.0) then command_once("laminar/b58/lighting/flood_light_switch") end
	
	command_once("laminar/b58/lighting/flood_light_switch")
	command_once("laminar/b58/lighting/panel_light_switch")
	
end
create_command("WeisAIR/b58/lights/cockpit_panel_lights_off", "cockpit_panel_lights_off", "cockpit_panel_lights_off()", "", "")



function increase_left_ignition_switch_begin()
		
	command_begin("sim/ignition/ignition_up_1")	
	
end

function increase_left_ignition_switch_end()
	
	dataref("left_ignition_switch_pos", "sim/cockpit/engine/ignition_on", "readonly",0)
	if(left_ignition_switch_pos < 4) then command_end("sim/ignition/ignition_up_1")
	else 
		command_end("sim/ignition/ignition_up_1")
		command_once("sim/ignition/ignition_down_1")
	end
	
end
create_command("WeisAIR/b58/engine/increase_left_ignition_switch", "increase_left_ignition_switch", "increase_left_ignition_switch_begin()", "", "increase_left_ignition_switch_end()")


function increase_right_ignition_switch_begin()
		
	command_begin("sim/ignition/ignition_up_2")	
	
end

function increase_right_ignition_switch_end()
	
	dataref("right_ignition_switch_pos", "sim/cockpit/engine/ignition_on", "readonly",1)
	if(right_ignition_switch_pos < 4) then command_end("sim/ignition/ignition_up_2")
	else 
		command_end("sim/ignition/ignition_up_2")
		command_once("sim/ignition/ignition_down_2")
	end
	
end
create_command("WeisAIR/b58/engine/increase_right_ignition_switch", "increase_right_ignition_switch", "increase_right_ignition_switch_begin()", "", "increase_right_ignition_switch_end()")