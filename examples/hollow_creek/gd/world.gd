extends Node3D
## The level's static scenery. The zombies' navmesh under Navigation is baked by the build
## and saved with the scene; it is only baked here if the scene comes without one.

@export var bake_navigation := true


func _ready() -> void:
	var region: NavigationRegion3D = $Navigation
	if region.navigation_mesh.get_polygon_count() > 0:
		print("NAVMESH_READY polygons=", region.navigation_mesh.get_polygon_count())
	elif bake_navigation:
		region.bake_navigation_mesh(false)
		print("NAVMESH_BAKED polygons=", region.navigation_mesh.get_polygon_count())
