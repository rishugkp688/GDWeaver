extends Node3D
## The level's static scenery. Bakes the zombies' navmesh from the static colliders under
## Navigation when it loads (Godot can only bake a region that is inside the scene tree).

@export var bake_navigation := true


func _ready() -> void:
	if bake_navigation:
		var region: NavigationRegion3D = $Navigation
		region.bake_navigation_mesh(false)
		print("NAVMESH_BAKED polygons=", region.navigation_mesh.get_polygon_count())
