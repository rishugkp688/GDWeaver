"""The README quickstart: a small 3D scene, authored in Python, saved as a native scene.

    python examples/quickstart.py /path/to/new_folder
    godot --path /path/to/new_folder          # stock Godot, no SDK needed
"""
import sys

import godot_sdk as gd


def build(path, godot=None):
    with gd.open_project(path, create=True, godot=godot) as project:
        scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))

        floor = scene.root.add(gd.StaticBody3D(name="Floor"))
        floor.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(20, 0.2, 20))))
        floor.add(gd.MeshInstance3D(mesh=gd.BoxMesh(size=(20, 0.2, 20))))

        wood = gd.StandardMaterial3D(albedo_color=gd.Color("#a0703c"), roughness=0.8)
        box = scene.root.add(gd.RigidBody3D(name="Box", position=(0, 3, 0)))
        box.add(gd.CollisionShape3D(shape=gd.BoxShape3D()))
        box.add(gd.MeshInstance3D(mesh=gd.BoxMesh(material=wood)))

        scene.root.add(gd.DirectionalLight3D(name="Sun", rotation_degrees=(-50, 30, 0), shadow_enabled=True))
        scene.root.add(gd.Camera3D(name="Camera",
                                   transform=gd.Transform3D(origin=(0, 3, 8)).looking_at((0, 0.5, 0))))
        scene.root.add(gd.WorldEnvironment(environment=gd.Environment(
            background_mode=gd.Environment.BG_SKY, sky=gd.Sky(sky_material=gd.ProceduralSkyMaterial()))))

        box.position.y += 1          # bound value: writes position:y back to the node
        scene.save()                 # owners set, packed, saved, reloaded and compared
        project.settings["application/run/main_scene"] = "res://main.tscn"

        with project.play() as game:  # gameplay check inside the session: the box falls
            game.advance(120, physics=True)
            assert game.find("Box").position.y < 1.0
    return path


if __name__ == "__main__":
    print(build(sys.argv[1]))
