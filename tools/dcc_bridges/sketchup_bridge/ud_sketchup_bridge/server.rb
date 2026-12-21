# frozen_string_literal: true
# UltimateDESIGN SketchUp Live Bridge Loopback Server
# Protocol: Newline-delimited JSON-RPC over TCP on 127.0.0.1:19831
# Security invariants:
#   - Binds strictly to 127.0.0.1 (never wildcard or remote interfaces)
#   - Mandatory per-session auth token checked in constant time
#   - Main-thread safe execution via UI.start_timer queue dispatch
#   - Strictly allowlisted semantic commands; ZERO dynamic code execution

require 'sketchup.rb'
require 'socket'
require 'json'
require 'securerandom'
require 'base64'
require 'tmpdir'
require 'thread'

module UltimateDESIGN
  module SketchUpBridge
    LOOPBACK_HOST = '127.0.0.1'
    DEFAULT_PORT = 19831
    PROTOCOL_VERSION = 'ud-dcc-rpc.v1'
    MAX_REQUEST_BYTES = 16 * 1024 * 1024

    ALLOWED_COMMANDS = %w[
      ping
      get_scene_info
      sync_scene_ir
      modify_building_params
      set_camera_scene
      set_shadow_time
      capture_viewport_png
    ].freeze

    TAG_NAMES = %w[
      UD_01_Boundary
      UD_02_Setback
      UD_03_Existing
      UD_04_Proposed_Podium
      UD_05_Proposed_Tower
      UD_06_Roads
      UD_07_GreenWater
    ].freeze

    MATERIAL_PALETTE = {
      'existing_gray' => [205, 209, 214, 1.0],
      'proposed_podium' => [232, 198, 152, 1.0],
      'proposed_tower' => [186, 212, 238, 1.0],
      'proposed_roof' => [146, 160, 174, 1.0],
      'road_asphalt' => [96, 102, 110, 1.0],
      'green_park' => [138, 188, 132, 1.0],
      'water_blue' => [118, 176, 218, 0.85],
      'boundary_red' => [216, 62, 54, 0.25],
      'setback_amber' => [235, 168, 52, 0.20]
    }.freeze

    class BridgeServer
      attr_reader :port, :running

      def initialize(port: nil, auth_key: nil)
        env_port = ENV['UD_SKETCHUP_BRIDGE_PORT']
        @port = (port || (env_port && env_port.to_i > 0 ? env_port.to_i : DEFAULT_PORT)).to_i
        env_key = ENV['UD_BRIDGE_TOKEN']
        @auth_key = (auth_key && !auth_key.empty?) ? auth_key.to_s : ((env_key && !env_key.empty?) ? env_key.to_s : SecureRandom.hex(16))
        @running = false
        @server = nil
        @accept_thread = nil
        @timer_id = nil
        @work_queue = Queue.new
      end

      def start
        return false if @running

        @server = TCPServer.new(LOOPBACK_HOST, @port)
        @running = true
        @timer_id = UI.start_timer(0.05, true) { drain_queue }
        @accept_thread = Thread.new { accept_loop }
        true
      rescue StandardError => e
        stop
        UI.messagebox("UltimateDESIGN Bridge failed to start on #{LOOPBACK_HOST}:#{@port}: #{e.message}")
        false
      end

      def stop
        @running = false
        if @timer_id
          UI.stop_timer(@timer_id)
          @timer_id = nil
        end
        if @server
          begin
            @server.close
          rescue StandardError
            nil
          end
          @server = nil
        end
        if @accept_thread
          @accept_thread.kill
          @accept_thread = nil
        end
        true
      end

      def connection_summary
        "Host: #{LOOPBACK_HOST}\nPort: #{@port}\nAuth Key: #{@auth_key}"
      end

      private

      def secure_compare(a, b)
        sa = a.to_s
        sb = b.to_s
        return false if sa.empty? || sa.bytesize != sb.bytesize

        diff = 0
        sa.bytes.zip(sb.bytes) { |x, y| diff |= (x ^ y) }
        diff == 0
      end

      def accept_loop
        while @running && @server
          begin
            client = @server.accept
            Thread.new(client) { |sock| handle_client(sock) }
          rescue IOError, Errno::EBADF
            break
          rescue StandardError
            next
          end
        end
      end

      def handle_client(sock)
        line = sock.gets("\n", MAX_REQUEST_BYTES)
        if line.nil? || line.strip.empty?
          write_response(sock, { status: 'error', reason_code: 'EMPTY_REQUEST' })
          return
        end

        payload = JSON.parse(line)
        unless payload.is_a?(Hash)
          write_response(sock, { status: 'error', reason_code: 'INVALID_JSON_OBJECT' })
          return
        end

        provided = payload['token'].to_s
        unless secure_compare(provided, @auth_key)
          write_response(sock, { status: 'error', reason_code: 'UNAUTHORIZED_BRIDGE_TOKEN' })
          return
        end

        cmd = payload['command'].to_s
        unless ALLOWED_COMMANDS.include?(cmd)
          write_response(sock, { status: 'error', reason_code: 'COMMAND_NOT_ALLOWLISTED', command: cmd })
          return
        end

        params = payload['params'].is_a?(Hash) ? payload['params'] : {}
        reply_q = Queue.new
        @work_queue.push([cmd, params, reply_q])
        result = reply_q.pop
        write_response(sock, result)
      rescue JSON::ParserError
        write_response(sock, { status: 'error', reason_code: 'INVALID_JSON' })
      rescue StandardError => e
        write_response(sock, { status: 'error', reason_code: 'BRIDGE_INTERNAL_ERROR', message: e.message.to_s[0, 240] })
      ensure
        begin
          sock.close unless sock.closed?
        rescue StandardError
          nil
        end
      end

      def write_response(sock, obj)
        sock.write("#{JSON.generate(obj)}\n")
        sock.flush
      rescue StandardError
        nil
      end

      def drain_queue
        processed = 0
        while processed < 8 && !@work_queue.empty?
          cmd, params, reply_q = @work_queue.pop(true)
          processed += 1
          reply = execute_command_on_main_thread(cmd, params)
          reply_q.push(reply)
        end
      rescue ThreadError
        nil
      end

      def execute_command_on_main_thread(cmd, params)
        case cmd
        when 'ping'
          handle_ping
        when 'get_scene_info'
          handle_get_scene_info
        when 'sync_scene_ir'
          handle_sync_scene_ir(params)
        when 'modify_building_params'
          handle_modify_building_params(params)
        when 'set_camera_scene'
          handle_set_camera_scene(params)
        when 'set_shadow_time'
          handle_set_shadow_time(params)
        when 'capture_viewport_png'
          handle_capture_viewport_png(params)
        else
          { status: 'error', reason_code: 'COMMAND_NOT_ALLOWLISTED' }
        end
      rescue StandardError => e
        { status: 'error', reason_code: 'SKETCHUP_EXEC_ERROR', message: e.message.to_s[0, 300] }
      end

      def handle_ping
        {
          status: 'ok',
          reason_code: 'OK',
          target: 'sketchup',
          protocol: PROTOCOL_VERSION,
          version: Sketchup.version.to_s,
          port: @port
        }
      end

      def handle_get_scene_info
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        ud_groups = model.entities.grep(Sketchup::Group).select do |g|
          !g.get_attribute('UltimateDESIGN', 'stable_uid').nil?
        end
        {
          status: 'ok',
          reason_code: 'OK',
          target: 'sketchup',
          model_title: model.title.to_s,
          ud_building_count: ud_groups.length,
          tag_count: model.layers.length,
          pages: model.pages.map(&:name),
          shadow_lat: model.shadow_info['Latitude'],
          shadow_lon: model.shadow_info['Longitude']
        }
      end

      def ensure_tags(model)
        tags = {}
        TAG_NAMES.each do |name|
          layer = model.layers[name] || model.layers.add(name)
          tags[name] = layer
        end
        tags
      end

      def ensure_materials(model)
        mats = {}
        MATERIAL_PALETTE.each do |key, rgba|
          mat_name = "UD_#{key}"
          mat = model.materials[mat_name] || model.materials.add(mat_name)
          mat.color = Sketchup::Color.new(rgba[0], rgba[1], rgba[2])
          mat.alpha = rgba[3] if rgba[3] < 1.0
          mats[key] = mat
        end
        mats
      end

      def ring_to_points_m(ring, z_m = 0.0)
        return [] unless ring.is_a?(Array) && ring.length >= 3

        pts = ring.map do |pt|
          Geom::Point3d.new(pt[0].to_f.m, pt[1].to_f.m, z_m.to_f.m)
        end
        pts.pop if pts.length > 3 && pts.first == pts.last
        pts
      end

      def extrude_polygon_into_group(parent_entities, ring, z_base_m, height_m, material, tag, group_name)
        pts = ring_to_points_m(ring, z_base_m)
        return nil if pts.length < 3 || height_m.to_f <= 0.0

        grp = parent_entities.add_group
        grp.name = group_name.to_s
        grp.layer = tag if tag
        face = grp.entities.add_face(pts)
        return grp unless face

        face.reverse! if face.normal.z < 0
        face.material = material if material
        face.back_material = material if material
        face.pushpull(height_m.to_f.m)
        grp.material = material if material
        grp
      end

      def handle_sync_scene_ir(params)
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        scene = params['scene_ir'].is_a?(Hash) ? params['scene_ir'] : params
        buildings = scene['buildings'].is_a?(Array) ? scene['buildings'] : []
        roads = scene['roads'].is_a?(Array) ? scene['roads'] : []
        greens = scene['green_water'].is_a?(Array) ? scene['green_water'] : []
        cameras = scene['cameras'].is_a?(Array) ? scene['cameras'] : []

        model.start_operation('UltimateDESIGN Scene Sync', true)
        begin
          tags = ensure_tags(model)
          mats = ensure_materials(model)

          # Remove previous UltimateDESIGN managed groups before rebuild
          stale = model.entities.grep(Sketchup::Group).select do |g|
            g.get_attribute('UltimateDESIGN', 'managed') == true
          end
          model.entities.erase_entities(stale) unless stale.empty?

          built_count = 0
          buildings.each_with_index do |b, idx|
            next unless b.is_a?(Hash)

            uid = (b['stable_uid'] || b['building_id'] || "bldg_#{idx + 1}").to_s
            role = (b['role'] || 'proposed').to_s
            fp = b['footprint_local_m']
            next unless fp.is_a?(Array) && fp.length >= 3

            podium_h = (b['podium_height_m'] || 0.0).to_f
            tower_h = (b['tower_height_m'] || 0.0).to_f
            total_h = (b['height_m'] || (podium_h + tower_h)).to_f
            podium_h = total_h if podium_h <= 0.0 && tower_h <= 0.0 && total_h > 0.0

            tag = role == 'existing' ? tags['UD_03_Existing'] : tags['UD_04_Proposed_Podium']
            mat = role == 'existing' ? mats['existing_gray'] : mats['proposed_podium']

            grp = extrude_polygon_into_group(model.entities, fp, 0.0, podium_h, mat, tag, "UD_#{uid}")
            next unless grp

            grp.set_attribute('UltimateDESIGN', 'managed', true)
            grp.set_attribute('UltimateDESIGN', 'stable_uid', uid)
            grp.set_attribute('UltimateDESIGN', 'role', role)
            grp.set_attribute('UltimateDESIGN', 'height_m', total_h)
            grp.set_attribute('UltimateDESIGN', 'floors', (b['floors'] || 0).to_i)
            grp.set_attribute('UltimateDESIGN', 'gfa_m2', (b['gfa_m2'] || 0.0).to_f)
            grp.set_attribute('UltimateDESIGN', 'landuse_code', (b['landuse_code'] || '').to_s)

            if role != 'existing' && tower_h > 0.0
              tower_fp = b['tower_footprint_local_m'].is_a?(Array) ? b['tower_footprint_local_m'] : fp
              tgrp = extrude_polygon_into_group(
                grp.entities,
                tower_fp,
                podium_h,
                tower_h,
                mats['proposed_tower'],
                tags['UD_05_Proposed_Tower'],
                "UD_#{uid}_Tower"
              )
              tgrp.set_attribute('UltimateDESIGN', 'stable_uid', uid) if tgrp
            end
            built_count += 1
          end

          greens.each_with_index do |gw, idx|
            next unless gw.is_a?(Hash) && gw['polygon_local_m'].is_a?(Array)

            kind = (gw['kind'] || 'park').to_s
            mat = kind == 'water' ? mats['water_blue'] : mats['green_park']
            g = extrude_polygon_into_group(model.entities, gw['polygon_local_m'], 0.0, 0.15, mat, tags['UD_07_GreenWater'], "UD_GW_#{idx + 1}")
            g.set_attribute('UltimateDESIGN', 'managed', true) if g
          end

          roads.each_with_index do |rd, idx|
            next unless rd.is_a?(Hash) && rd['polygon_local_m'].is_a?(Array)

            r = extrude_polygon_into_group(model.entities, rd['polygon_local_m'], 0.0, 0.08, mats['road_asphalt'], tags['UD_06_Roads'], "UD_Road_#{idx + 1}")
            r.set_attribute('UltimateDESIGN', 'managed', true) if r
          end

          apply_shadow_params(model, params)
          apply_cameras(model, cameras)
          model.commit_operation
          {
            status: 'ok',
            reason_code: 'OK',
            target: 'sketchup',
            scene_id: (scene['scene_id'] || '').to_s,
            synced_buildings: built_count
          }
        rescue StandardError => e
          model.abort_operation
          raise e
        end
      end

      def handle_modify_building_params(params)
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        uid = (params['stable_uid'] || params['building_id'] || '').to_s
        return { status: 'error', reason_code: 'MISSING_BUILDING_UID' } if uid.empty?

        target_grp = model.entities.grep(Sketchup::Group).find do |g|
          g.get_attribute('UltimateDESIGN', 'stable_uid').to_s == uid
        end
        return { status: 'error', reason_code: 'BUILDING_NOT_FOUND', stable_uid: uid } unless target_grp

        new_h = params['height_m'].to_f
        old_h = target_grp.get_attribute('UltimateDESIGN', 'height_m').to_f
        model.start_operation('UltimateDESIGN Modify Building', true)
        begin
          if new_h > 0.0 && old_h > 0.0
            ratio = new_h / old_h
            origin = target_grp.bounds.min
            tr = Geom::Transformation.scaling(origin, 1.0, 1.0, ratio)
            target_grp.transform!(tr)
            target_grp.set_attribute('UltimateDESIGN', 'height_m', new_h)
          end
          target_grp.set_attribute('UltimateDESIGN', 'floors', params['floors'].to_i) if params.key?('floors')
          model.commit_operation
          { status: 'ok', reason_code: 'OK', stable_uid: uid, height_m: new_h > 0.0 ? new_h : old_h }
        rescue StandardError => e
          model.abort_operation
          raise e
        end
      end

      def apply_shadow_params(model, params)
        si = model.shadow_info
        si['Latitude'] = params['latitude'].to_f if params.key?('latitude')
        si['Longitude'] = params['longitude'].to_f if params.key?('longitude')
        day = (params['standard_day'] || 'dahan').to_s
        hour = (params['hour'] || 12).to_i
        month = day == 'dongzhi' ? 12 : 1
        mday = day == 'dongzhi' ? 21 : 20
        si['ShadowTime'] = Time.utc(2026, month, mday, hour, 0, 0)
        si['DisplayShadows'] = true
      end

      def apply_cameras(model, cameras)
        return unless cameras.is_a?(Array) && !cameras.empty?

        view = model.active_view
        cameras.each do |cam|
          next unless cam.is_a?(Hash) && cam['eye'].is_a?(Array) && cam['target'].is_a?(Array)

          name = (cam['name'] || 'UD_View').to_s
          eye = Geom::Point3d.new(cam['eye'][0].to_f.m, cam['eye'][1].to_f.m, cam['eye'][2].to_f.m)
          target = Geom::Point3d.new(cam['target'][0].to_f.m, cam['target'][1].to_f.m, cam['target'][2].to_f.m)
          up = Geom::Vector3d.new(0, 0, 1)
          view.camera = Sketchup::Camera.new(eye, target, up)
          existing = model.pages[name]
          existing ? existing.update : model.pages.add(name)
        end
      end

      def handle_set_camera_scene(params)
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        preset = (params['camera_preset'] || params['name'] || '').to_s
        page = model.pages[preset]
        if page
          model.pages.selected_page = page
          return { status: 'ok', reason_code: 'OK', camera_preset: preset }
        end
        if params['eye'].is_a?(Array) && params['target'].is_a?(Array)
          eye = Geom::Point3d.new(params['eye'][0].to_f.m, params['eye'][1].to_f.m, params['eye'][2].to_f.m)
          target = Geom::Point3d.new(params['target'][0].to_f.m, params['target'][1].to_f.m, params['target'][2].to_f.m)
          model.active_view.camera = Sketchup::Camera.new(eye, target, Geom::Vector3d.new(0, 0, 1))
          return { status: 'ok', reason_code: 'OK', camera_preset: preset.empty? ? 'custom' : preset }
        end
        { status: 'error', reason_code: 'CAMERA_PRESET_NOT_FOUND', camera_preset: preset }
      end

      def handle_set_shadow_time(params)
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        apply_shadow_params(model, params)
        {
          status: 'ok',
          reason_code: 'OK',
          latitude: model.shadow_info['Latitude'],
          longitude: model.shadow_info['Longitude'],
          shadow_time: model.shadow_info['ShadowTime'].to_s
        }
      end

      def handle_capture_viewport_png(params)
        model = Sketchup.active_model
        return { status: 'error', reason_code: 'NO_ACTIVE_MODEL' } unless model

        if params['camera_preset']
          page = model.pages[params['camera_preset'].to_s]
          model.pages.selected_page = page if page
        end
        width = [[params['width'].to_i, 320].max, 1920].min
        height = [[params['height'].to_i, 240].max, 1280].min
        width = 960 if params['width'].nil?
        height = 640 if params['height'].nil?

        tmp_path = File.join(Dir.tmpdir, "ud_su_capture_#{SecureRandom.hex(6)}.png")
        ok = model.active_view.write_image(
          filename: tmp_path,
          width: width,
          height: height,
          antialias: true,
          transparent: false
        )
        return { status: 'error', reason_code: 'VIEWPORT_CAPTURE_FAILED' } unless ok && File.exist?(tmp_path)

        raw = File.binread(tmp_path)
        File.delete(tmp_path) if File.exist?(tmp_path)
        {
          status: 'ok',
          reason_code: 'OK',
          target: 'sketchup',
          width: width,
          height: height,
          mime_type: 'image/png',
          png_base64: Base64.strict_encode64(raw)
        }
      end
    end

    @server_instance = nil

    def self.server
      @server_instance ||= BridgeServer.new
    end

    def self.start_bridge
      server.start
    end

    def self.stop_bridge
      server.stop
    end

    unless file_loaded?(__FILE__)
      menu = UI.menu('Extensions').add_submenu('UltimateDESIGN Bridge')
      menu.add_item('Start Loopback Bridge (127.0.0.1:19831)') { start_bridge }
      menu.add_item('Stop Loopback Bridge') { stop_bridge }
      menu.add_item('Show Connection Info') { UI.messagebox(server.connection_summary) }
      file_loaded(__FILE__)
    end
  end
end
