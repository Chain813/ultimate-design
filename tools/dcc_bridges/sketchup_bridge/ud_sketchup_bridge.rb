# frozen_string_literal: true
# UltimateDESIGN SketchUp Live Bridge Extension Registrar
# Install via SketchUp: Window -> Extension Manager -> Install Extension (.rbz)
# Security: Loopback-only (127.0.0.1:19831), mandatory token auth, allowlisted commands, zero dynamic code execution.

require 'sketchup.rb'
require 'extensions.rb'

module UltimateDESIGN
  module SketchUpBridge
    EXTENSION_NAME = 'UltimateDESIGN SketchUp Bridge'
    EXTENSION_VERSION = '1.0.0'

    unless file_loaded?(__FILE__)
      ext = SketchupExtension.new(
        EXTENSION_NAME,
        'ud_sketchup_bridge/server'
      )
      ext.description = 'Loopback JSON-RPC bridge for UltimateDESIGN Harness L5-B (127.0.0.1:19831).'
      ext.version = EXTENSION_VERSION
      ext.copyright = '2026 UltimateDESIGN'
      ext.creator = 'UltimateDESIGN Team'
      Sketchup.register_extension(ext, true)
      file_loaded(__FILE__)
    end
  end
end
