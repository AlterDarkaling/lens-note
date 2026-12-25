"""Isolated automated test suite for lens-note."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import lens_note
from src.app_paths import (
    get_aliases_path,
    get_app_data_dir,
    get_cache_path,
    get_config_path,
    get_output_dir,
    get_resource_dir,
    get_template_path,
    get_tools_search_dirs,
    get_user_aliases_path,
    get_user_tools_dir,
    is_frozen,
)
from src.exif_scanner import _apply_burst_folding, _compact_exif_record, _resolve_outing_parts, _run_exiftool_batch, scan_libraries
from src.exiftool_setup import install_exiftool, resolve_exiftool
from src.gear_normalizer import GearNormalizer
from src.gui_qt import (
    THEMES,
    build_theme_qss,
    find_latest_report,
    format_gui_summary,
    format_scan_diagnostics,
    collect_observed_lenses_from_cache,
    launch_qt_gui,
    list_saved_reports,
    load_user_aliases,
    merge_dropped_folders,
    parse_exclude_text,
    resolve_theme_palette,
    save_user_aliases,
)
from src.rating_sources import (
    _norm_dir_key,
    collect_all_software_ratings,
    discover_pixcake_dbs,
    read_capture_one_ratings,
    read_lightroom_ratings,
    read_luminar_ratings,
    read_pixcake_ratings,
    read_pixpretty_ratings,
)
from src.report_builder import build_html_report, build_report_payload


class TestGearNormalizer(unittest.TestCase):
    def setUp(self):
        self.norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")

    def test_camera_aliases_and_five_gear_types(self):
        name, gtype, crop = self.norm.normalize_camera("SONY", "ILCE-6400")
        self.assertEqual(name, "Sony α6400")
        self.assertEqual(gtype, "camera")
        self.assertEqual(crop, 1.5)

        cname, cgtype, ccrop = self.norm.normalize_camera("Canon", "Canon EOS M50m2")
        self.assertEqual(cname, "Canon EOS M50 Mark II")
        self.assertEqual(cgtype, "camera")
        self.assertEqual(ccrop, 1.6)

        dname, dgtype, dcrop = self.norm.normalize_camera("DJI", "FC8582")
        self.assertEqual(dname, "DJI Mini 4 Pro")
        self.assertEqual(dgtype, "drone")
        self.assertGreater(dcrop, 3.0)

        gname, ggtype, _ = self.norm.normalize_camera("DJI", "PP-101")
        self.assertEqual(gname, "DJI Osmo Pocket 3")
        self.assertEqual(ggtype, "gimbal")

        aname, agtype, _ = self.norm.normalize_camera("GoPro", "HERO12 Black")
        self.assertEqual(agtype, "action")
        self.assertIn("HERO12", aname)

        _, agtype2, _ = self.norm.normalize_camera("Insta360", "X4")
        self.assertEqual(agtype2, "action")

        pname, pgtype, _ = self.norm.normalize_camera("Apple", "iPhone 15 Pro")
        self.assertEqual(pgtype, "phone")
        self.assertIn("iPhone 15 Pro", pname)

    def test_lens_and_focal_and_orientation(self):
        self.assertEqual(self.norm.normalize_lens("----", "", "FE 35mm F1.8", ""), "FE 35mm F1.8")
        self.assertEqual(self.norm.normalize_lens("0.0 mm f/0.0", "Unknown", "", ""), "")
        eq35, phys = self.norm.compute_focal_lengths(56.0, None, 1.5)
        self.assertEqual(eq35, 84)
        self.assertEqual(phys, 56.0)

        self.assertEqual(self.norm.compute_orientation(6000, 4000, 1), "L")
        self.assertEqual(self.norm.compute_orientation(6000, 4000, 6), "P")
        self.assertEqual(self.norm.compute_orientation(4000, 4000, 1), "S")
        self.assertEqual(self.norm.compute_orientation(None, 4000, 1), "U")

    def test_user_aliases_override_bundled_and_cache_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            user_alias = td / "user_aliases.json"
            save_user_aliases(
                user_alias,
                {
                    "lenses": {
                        "24.0 mm f/1.7": "My Custom 24mm Prime",
                        "TAMRON E 28-75mm F2.8 A063": "Tamron 28-75mm G2",
                    },
                    "cameras": {"ILCE-7M4": "Sony A7M4 Personal"},
                },
            )
            loaded = load_user_aliases(user_alias)
            self.assertEqual(loaded["lenses"]["24.0 mm f/1.7"], "My Custom 24mm Prime")

            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json", user_alias)
            self.assertEqual(norm.normalize_lens("24.0 mm f/1.7", "", "", ""), "My Custom 24mm Prime")
            self.assertEqual(norm.normalize_lens("TAMRON E 28-75mm F2.8 A063", "", "", ""), "Tamron 28-75mm G2")
            self.assertEqual(norm.normalize_camera("SONY", "ILCE-7M4")[0], "Sony A7M4 Personal")

            cache_p = td / "exif_cache.json"
            cache_p.write_text(
                json.dumps(
                    {
                        "version": 3,
                        "entries": {
                            "a": {"meta": {"ft": "ARW", "lm": "TAMRON E 28-75mm F2.8 A063"}},
                            "b": {"meta": {"ft": "ARW", "lm": "TAMRON E 28-75mm F2.8 A063"}},
                            "c": {"meta": {"ft": "JPEG", "lm": "FE 35mm F1.4 GM"}},
                            "x": {"meta": {"ft": "XMP", "lm": "ignored"}},
                        },
                    }
                ),
                encoding="utf-8",
            )
            obs = collect_observed_lenses_from_cache(cache_p, GearNormalizer(PROJECT_ROOT / "gear_aliases.json"), loaded["lenses"])
            raws = [r["raw"] for r in obs]
            self.assertIn("TAMRON E 28-75mm F2.8 A063", raws)
            self.assertIn("24.0 mm f/1.7", raws)
            self.assertNotIn("ignored", raws)
            top = obs[0]
            self.assertEqual(top["raw"], "TAMRON E 28-75mm F2.8 A063")
            self.assertEqual(top["count"], 2)
            self.assertEqual(top["user_target"], "Tamron 28-75mm G2")


class TestBurstFolding(unittest.TestCase):
    def _mk(self, ts, **kw):
        base = {
            "date": "2026-05-01", "hour": 10, "ts": ts, "has_sub": 0,
            "stem": f"dsc{int(ts*1000)}", "drive_mode": "", "seq": 0, "burst_uuid": "",
            "outing": "ShootA", "camera": "Sony α6700", "lens": "E 17-70mm",
            "gear_type": "camera", "fl35": 52, "fl_phys": 35.0,
            "rating": 0, "pick": 0, "orient": "L",
        }
        base.update(kw)
        return base

    def test_explicit_single_never_folded(self):
        photos = [
            self._mk(1000.1, drive_mode="single", has_sub=1),
            self._mk(1000.9, drive_mode="single", has_sub=1),
            self._mk(1001.7, drive_mode="single", has_sub=1),
        ]
        groups, folded = _apply_burst_folding(photos)
        self.assertEqual(groups, 0)
        self.assertEqual(folded, 0)
        self.assertTrue(all(p["burst_rep"] == 1 for p in photos))

    def test_hardware_burst_with_seq_reset_and_star_inheritance(self):
        # Round 1: seq 7 -> 13 (deleted frames in between, dt=1.0s), frame #2 has 5 stars
        # Round 2: seq resets to 1 only 1.0s later -> must split into separate composition!
        photos = [
            self._mk(1000.0, drive_mode="burst", seq=7, rating=0),
            self._mk(1001.0, drive_mode="burst", seq=13, rating=5, pick=1),
            self._mk(1002.0, drive_mode="burst", seq=1, rating=0),
        ]
        groups, folded = _apply_burst_folding(photos)
        self.assertEqual(groups, 1)
        self.assertEqual(folded, 1)
        self.assertEqual(photos[0]["burst_rep"], 0)
        self.assertEqual(photos[1]["burst_rep"], 1)
        self.assertEqual(photos[1]["burst_rating"], 5)
        self.assertEqual(photos[1]["burst_pick"], 1)
        self.assertEqual(photos[2]["burst_rep"], 1)
        self.assertEqual(photos[2]["burst_rating"], 0)

    def test_bracketing_and_burst_uuid(self):
        photos = [
            self._mk(2000.0, drive_mode="bracket", seq=1),
            self._mk(2001.2, drive_mode="bracket", seq=2, rating=4),
            self._mk(2002.4, drive_mode="bracket", seq=3),
            self._mk(3000.0, burst_uuid="UUID-1", camera="iPhone 15 Pro"),
            self._mk(3000.2, burst_uuid="UUID-1", camera="iPhone 15 Pro", rating=3),
        ]
        groups, folded = _apply_burst_folding(photos)
        self.assertEqual(groups, 2)
        self.assertEqual(folded, 3)
        self.assertEqual(photos[1]["burst_rep"], 1)
        self.assertEqual(photos[1]["burst_rating"], 4)
        self.assertEqual(photos[4]["burst_rep"], 1)
        self.assertEqual(photos[4]["burst_rating"], 3)

    def test_unknown_drive_subsec_and_integer_fallback(self):
        # With subsec: 0.4s folded, 1.1s not folded
        p_sub = [
            self._mk(4000.1, drive_mode="", has_sub=1),
            self._mk(4000.5, drive_mode="", has_sub=1, rating=3),
            self._mk(4001.6, drive_mode="", has_sub=1),
        ]
        g1, f1 = _apply_burst_folding(p_sub)
        self.assertEqual((g1, f1), (1, 1))
        self.assertEqual(p_sub[1]["burst_rep"], 1)
        self.assertEqual(p_sub[2]["burst_rep"], 1)

        # Without subsec: exact same second folded, +1s not folded
        p_int = [
            self._mk(5000.0, drive_mode="", has_sub=0, stem="a"),
            self._mk(5000.0, drive_mode="", has_sub=0, stem="b"),
            self._mk(5001.0, drive_mode="", has_sub=0, stem="c"),
        ]
        g2, f2 = _apply_burst_folding(p_int)
        self.assertEqual((g2, f2), (1, 1))
        self.assertEqual(p_int[2]["burst_rep"], 1)


class TestRatingSources(unittest.TestCase):
    def test_all_five_databases_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            photo_dir = td / "2026" / "2026-05-01"
            photo_dir.mkdir(parents=True)
            dnorm = os.path.normpath(str(photo_dir)).rstrip("\\/").lower()

            lr_db = td / "test.lrcat"
            con = sqlite3.connect(lr_db)
            con.executescript("""
                CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, absolutePath TEXT);
                CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, rootFolder INTEGER, pathFromRoot TEXT);
                CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, folder INTEGER, baseName TEXT, extension TEXT);
                CREATE TABLE Adobe_images (id_local INTEGER PRIMARY KEY, rootFile INTEGER, rating INTEGER, pick INTEGER);
            """)
            con.execute("INSERT INTO AgLibraryRootFolder VALUES (1, ?)", (str(td / "2026"),))
            con.execute("INSERT INTO AgLibraryFolder VALUES (1, 1, '2026-05-01/')")
            con.execute("INSERT INTO AgLibraryFile VALUES (1, 1, 'DSC00001', 'ARW')")
            con.execute("INSERT INTO AgLibraryFile VALUES (2, 1, 'DSC00002', 'JPG')")
            con.execute("INSERT INTO Adobe_images VALUES (1, 1, 4, 0)")
            con.execute("INSERT INTO Adobe_images VALUES (2, 2, 0, 1)")
            con.commit()
            con.close()

            lr_map = read_lightroom_ratings(lr_db, allowed_exts={".arw", ".jpg"})
            self.assertEqual(lr_map[(dnorm, "dsc00001")], (4, 0))
            self.assertEqual(lr_map[(dnorm, "dsc00002")], (0, 1))

            c1_db = td / "test.cocatalogdb"
            con = sqlite3.connect(c1_db)
            con.executescript("""
                CREATE TABLE ZPATHLOCATION (Z_PK INTEGER PRIMARY KEY, ZWINROOT TEXT, ZRELATIVEPATH TEXT);
                CREATE TABLE ZIMAGE (Z_PK INTEGER PRIMARY KEY, ZIMAGELOCATION INTEGER, ZIMAGEFILENAME TEXT, ZISTRASHED INTEGER);
                CREATE TABLE ZVARIANT (Z_PK INTEGER PRIMARY KEY, ZIMAGE INTEGER);
                CREATE TABLE ZVARIANTLAYER (Z_PK INTEGER PRIMARY KEY, ZVARIANT INTEGER);
                CREATE TABLE ZVARIANTMETADATA (Z_PK INTEGER PRIMARY KEY, ZLAYER INTEGER, ZBASIC_RATING INTEGER);
            """)
            con.execute("INSERT INTO ZPATHLOCATION VALUES (1, ?, '2026-05-01')", (str(td / "2026"),))
            con.execute("INSERT INTO ZIMAGE VALUES (1, 1, 'DSC00003.ARW', 0)")
            con.execute("INSERT INTO ZIMAGE VALUES (2, 1, 'DSC00004.ARW', 1)")
            con.execute("INSERT INTO ZVARIANT VALUES (1, 1), (2, 2)")
            con.execute("INSERT INTO ZVARIANTLAYER VALUES (1, 1), (2, 2)")
            con.execute("INSERT INTO ZVARIANTMETADATA VALUES (1, 1, 5), (2, 2, 5)")
            con.commit()
            con.close()

            c1_map = read_capture_one_ratings(c1_db, allowed_exts={".arw"})
            self.assertEqual(c1_map[(dnorm, "dsc00003")], (5, 0))
            self.assertNotIn((dnorm, "dsc00004"), c1_map)

            px_db = td / "project.db"
            con = sqlite3.connect(px_db)
            con.execute(
                "CREATE TABLE thumbnail (originalImagePath TEXT, starLevel INTEGER, selectFlag INTEGER, isFavourite INTEGER, inRecycleBin INTEGER)"
            )
            con.execute("INSERT INTO thumbnail VALUES (?, 3, 1, 0, 0)", (str(photo_dir / "DSC00005.JPG"),))
            con.execute("INSERT INTO thumbnail VALUES (?, 5, 1, 1, 1)", (str(photo_dir / "DSC00006.JPG"),))
            con.commit()
            con.close()

            px_map = read_pixcake_ratings([px_db], allowed_exts={".jpg"})
            self.assertEqual(px_map[(dnorm, "dsc00005")], (3, 1))
            self.assertNotIn((dnorm, "dsc00006"), px_map)

            pp_db = td / "projects_v4.db"
            con = sqlite3.connect(pp_db)
            con.executescript("""
                CREATE TABLE projects (project_id INTEGER PRIMARY KEY, del_states INTEGER);
                CREATE TABLE images (project_id INTEGER, root_path_id TEXT, relative_path TEXT, name TEXT, level INTEGER, flag_mark INTEGER, is_del INTEGER);
            """)
            drv = photo_dir.drive
            if drv:
                pp_root = drv + "\\"
                pp_rel = str(photo_dir)[len(drv):]
            else:
                pp_root = "/"
                pp_rel = str(photo_dir).lstrip("/")
            con.execute("INSERT INTO projects VALUES (1, 0)")
            con.execute("INSERT INTO images VALUES (1, ?, ?, 'DSC00007.ARW', 2, 1, 0)", (pp_root, pp_rel))
            con.execute("INSERT INTO images VALUES (1, ?, ?, 'DSC00008.ARW', 5, 1, 1)", (pp_root, pp_rel))
            con.commit()
            con.close()

            pp_map = read_pixpretty_ratings([pp_db], allowed_exts={".arw"})
            self.assertEqual(pp_map[(dnorm, "dsc00007")], (2, 1))
            self.assertNotIn((dnorm, "dsc00008"), pp_map)

            lum_db = td / "test.luminarneo"
            con = sqlite3.connect(lum_db)
            con.executescript("""
                CREATE TABLE volumes (_id_int_64 INTEGER PRIMARY KEY, info_wide_ch TEXT, guid_wide_ch TEXT);
                CREATE TABLE paths (_id_int_64 INTEGER PRIMARY KEY, volume_id_int_64 INTEGER, path_wide_ch TEXT);
                CREATE TABLE images (_id_int_64 INTEGER PRIMARY KEY, path_wide_ch TEXT, marked_to_delete_bool INTEGER);
                CREATE TABLE paths_images (_key_id_int_64 INTEGER, _val_id_int_64 INTEGER);
                CREATE TABLE image_user_attributes (_out_id_int_64 INTEGER, rating INTEGER, marker INTEGER, marked_to_delete_bool INTEGER, trash_bool INTEGER);
            """)
            con.execute("INSERT INTO volumes VALUES (1, ?, '')", (pp_root,))
            con.execute("INSERT INTO paths VALUES (1, 1, ?)", (pp_rel.lstrip("\\/"),))
            con.execute("INSERT INTO images VALUES (1, 'DSC00009.JPG', 0)")
            con.execute("INSERT INTO images VALUES (2, 'DSC00010.JPG', 0)")
            con.execute("INSERT INTO paths_images VALUES (1, 1), (1, 2)")
            con.execute("INSERT INTO image_user_attributes VALUES (1, 4, 1, 0, 0)")
            con.execute("INSERT INTO image_user_attributes VALUES (2, 5, 1, 0, 1)")
            con.commit()
            con.close()

            lum_map = read_luminar_ratings(lum_db, allowed_exts={".jpg"})
            self.assertEqual(lum_map[(dnorm, "dsc00009")], (4, 1))
            self.assertNotIn((dnorm, "dsc00010"), lum_map)

    def test_macos_capture_one_zmacroot_and_pixcake_app_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # 1. Capture One macOS catalog with ZMACROOT only
            c1_mac_db = td / "mac.cocatalogdb"
            con = sqlite3.connect(c1_mac_db)
            con.executescript("""
                CREATE TABLE ZPATHLOCATION (Z_PK INTEGER PRIMARY KEY, ZMACROOT TEXT, ZRELATIVEPATH TEXT);
                CREATE TABLE ZIMAGE (Z_PK INTEGER PRIMARY KEY, ZIMAGELOCATION INTEGER, ZIMAGEFILENAME TEXT, ZISTRASHED INTEGER);
                CREATE TABLE ZVARIANT (Z_PK INTEGER PRIMARY KEY, ZIMAGE INTEGER);
                CREATE TABLE ZVARIANTLAYER (Z_PK INTEGER PRIMARY KEY, ZVARIANT INTEGER);
                CREATE TABLE ZVARIANTMETADATA (Z_PK INTEGER PRIMARY KEY, ZLAYER INTEGER, ZBASIC_RATING INTEGER);
            """)
            con.execute("INSERT INTO ZPATHLOCATION VALUES (1, '/Users/alice/Photos/2026', '2026-05-01')")
            con.execute("INSERT INTO ZIMAGE VALUES (1, 1, 'DSC00003.ARW', 0)")
            con.execute("INSERT INTO ZVARIANT VALUES (1, 1)")
            con.execute("INSERT INTO ZVARIANTLAYER VALUES (1, 1)")
            con.execute("INSERT INTO ZVARIANTMETADATA VALUES (1, 1, 5)")
            con.commit()
            con.close()

            c1_map = read_capture_one_ratings(c1_mac_db, allowed_exts={".arw"})
            self.assertEqual(c1_map[(_norm_dir_key("/Users/alice/Photos/2026/2026-05-01"), "dsc00003")], (5, 0))

            # 2. macOS PixCake ~/Library/Application Support discovery
            home = td / "mac_home"
            px_db = home / "Library" / "Application Support" / "PixCake-qt_pro" / "db" / "proj1" / "project.db"
            px_db.parent.mkdir(parents=True)
            px_db.write_bytes(b"sqlite")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("pathlib.Path.home", return_value=home),
                mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}),
            ):
                found = discover_pixcake_dbs()
                self.assertIn(px_db.resolve(), found)

            # 3. POSIX paths in PixPretty and Luminar Neo (works regardless of host OS)
            pp_db = td / "pp_posix.db"
            con = sqlite3.connect(pp_db)
            con.executescript("""
                CREATE TABLE projects (project_id INTEGER PRIMARY KEY, del_states INTEGER);
                CREATE TABLE images (project_id INTEGER, root_path_id TEXT, relative_path TEXT, name TEXT, level INTEGER, flag_mark INTEGER, is_del INTEGER);
            """)
            con.execute("INSERT INTO projects VALUES (1, 0)")
            con.execute("INSERT INTO images VALUES (1, '/Volumes/SSD/2026', '2026-05-01', 'DSC00007.ARW', 3, 1, 0)")
            con.commit()
            con.close()
            pp_map = read_pixpretty_ratings([pp_db], allowed_exts={".arw"})
            self.assertEqual(pp_map[(_norm_dir_key("/Volumes/SSD/2026/2026-05-01"), "dsc00007")], (3, 1))

            lum_db = td / "lum_posix.luminarneo"
            con = sqlite3.connect(lum_db)
            con.executescript("""
                CREATE TABLE volumes (_id_int_64 INTEGER PRIMARY KEY, info_wide_ch TEXT, guid_wide_ch TEXT);
                CREATE TABLE paths (_id_int_64 INTEGER PRIMARY KEY, volume_id_int_64 INTEGER, path_wide_ch TEXT);
                CREATE TABLE images (_id_int_64 INTEGER PRIMARY KEY, path_wide_ch TEXT, marked_to_delete_bool INTEGER);
                CREATE TABLE paths_images (_key_id_int_64 INTEGER, _val_id_int_64 INTEGER);
                CREATE TABLE image_user_attributes (_out_id_int_64 INTEGER, rating INTEGER, marker INTEGER, marked_to_delete_bool INTEGER, trash_bool INTEGER);
            """)
            con.execute("INSERT INTO volumes VALUES (1, '/Volumes/SSD/2026', '')")
            con.execute("INSERT INTO paths VALUES (1, 1, '2026-05-01')")
            con.execute("INSERT INTO images VALUES (1, 'DSC00009.JPG', 0)")
            con.execute("INSERT INTO paths_images VALUES (1, 1)")
            con.execute("INSERT INTO image_user_attributes VALUES (1, 4, 0, 0, 0)")
            con.commit()
            con.close()
            lum_map = read_luminar_ratings(lum_db, allowed_exts={".jpg"})
            self.assertEqual(lum_map[(_norm_dir_key("/Volumes/SSD/2026/2026-05-01"), "dsc00009")], (4, 0))

    def test_capture_one_dual_columns_respect_host_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            c1_dual = td / "dual.cocatalogdb"
            win_root = str((td / "WinPhotos").resolve())
            con = sqlite3.connect(c1_dual)
            con.executescript("""
                CREATE TABLE ZPATHLOCATION (Z_PK INTEGER PRIMARY KEY, ZWINROOT TEXT, ZMACROOT TEXT, ZRELATIVEPATH TEXT);
                CREATE TABLE ZIMAGE (Z_PK INTEGER PRIMARY KEY, ZIMAGELOCATION INTEGER, ZIMAGEFILENAME TEXT, ZISTRASHED INTEGER);
                CREATE TABLE ZVARIANT (Z_PK INTEGER PRIMARY KEY, ZIMAGE INTEGER);
                CREATE TABLE ZVARIANTLAYER (Z_PK INTEGER PRIMARY KEY, ZVARIANT INTEGER);
                CREATE TABLE ZVARIANTMETADATA (Z_PK INTEGER PRIMARY KEY, ZLAYER INTEGER, ZBASIC_RATING INTEGER);
            """)
            con.execute(
                "INSERT INTO ZPATHLOCATION VALUES (1, ?, '/Users/alice/MacPhotos', '2026-05-01')",
                (win_root,),
            )
            con.execute("INSERT INTO ZIMAGE VALUES (1, 1, 'DSC00003.ARW', 0)")
            con.execute("INSERT INTO ZVARIANT VALUES (1, 1)")
            con.execute("INSERT INTO ZVARIANTLAYER VALUES (1, 1)")
            con.execute("INSERT INTO ZVARIANTMETADATA VALUES (1, 1, 5)")
            con.commit()
            con.close()

            with mock.patch.object(sys, "platform", "win32"):
                win_map = read_capture_one_ratings(c1_dual, allowed_exts={".arw"})
                self.assertIn((_norm_dir_key(os.path.join(win_root, "2026-05-01")), "dsc00003"), win_map)

            with mock.patch.object(sys, "platform", "darwin"):
                mac_map = read_capture_one_ratings(c1_dual, allowed_exts={".arw"})
                self.assertIn((_norm_dir_key("/Users/alice/MacPhotos/2026-05-01"), "dsc00003"), mac_map)

    def test_extra_catalogs_supplement_auto_discovery_including_pixcake(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            photo_dir = td / "Photos" / "2026"
            photo_dir.mkdir(parents=True)
            img_lr = photo_dir / "LR_01.JPG"
            img_px = photo_dir / "PX_02.JPG"
            img_lr.write_bytes(b"1")
            img_px.write_bytes(b"2")

            custom_lr = td / "ExternalDrive" / "MovedCatalog.lrcat"
            custom_lr.parent.mkdir(parents=True)
            conn = sqlite3.connect(custom_lr)
            conn.executescript("""
                CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, absolutePath TEXT);
                CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, rootFolder INTEGER, pathFromRoot TEXT);
                CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, folder INTEGER, baseName TEXT, extension TEXT);
                CREATE TABLE Adobe_images (id_local INTEGER PRIMARY KEY, rootFile INTEGER, rating REAL, pick REAL);
            """)
            conn.execute("INSERT INTO AgLibraryRootFolder VALUES (1, ?)", (str(td / "Photos") + os.sep,))
            conn.execute("INSERT INTO AgLibraryFolder VALUES (1, 1, '2026/')")
            conn.execute("INSERT INTO AgLibraryFile VALUES (1, 1, 'LR_01', 'JPG')")
            conn.execute("INSERT INTO Adobe_images VALUES (1, 1, 5.0, 1.0)")
            conn.commit()
            conn.close()

            custom_px = td / "CustomCake" / "project.db"
            custom_px.parent.mkdir(parents=True)
            conn = sqlite3.connect(custom_px)
            conn.execute("CREATE TABLE image (src_path TEXT, star INTEGER)")
            conn.execute("INSERT INTO image VALUES (?, 4)", (str(img_px),))
            conn.commit()
            conn.close()

            merged, labels, _locks, warns = collect_all_software_ratings(
                [photo_dir],
                allowed_exts={".jpg"},
                lang="en",
                pixcake_db_root="NONE",
                pixpretty_db_root="NONE",
                extra_catalogs=[str(custom_lr)],
            )
            self.assertEqual(warns, [])
            self.assertIn((_norm_dir_key(str(photo_dir)), "lr_01"), merged)
            self.assertEqual(merged[(_norm_dir_key(str(photo_dir)), "lr_01")], (5, 1))
            self.assertTrue(any("MovedCatalog.lrcat" in lbl for lbl in labels))

            px_found = discover_pixcake_dbs(str(td / "EmptyRoot"), extra_catalogs=[str(custom_px)])
            self.assertEqual(px_found, [custom_px.resolve()])


class TestScannerAndReport(unittest.TestCase):
    def test_multi_root_dedup_cache_and_html_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            root25 = td / "2025"
            root26 = td / "2026"
            other = td / "UnrelatedDocs"
            other.mkdir()
            (other / "ignore.jpg").write_bytes(b"fake")

            (root25 / "TripA").mkdir(parents=True)
            (root26 / "TripA").mkdir(parents=True)
            (root26 / "2026-08-01").mkdir(parents=True)
            (root26 / "backups").mkdir(parents=True)
            (root26 / "backups" / "ignored.jpg").write_bytes(b"fake")

            (root25 / "TripA" / "DSC0001.JPG").write_bytes(b"jpg1")
            (root25 / "TripA" / "DSC0001.ARW").write_bytes(b"arw1")
            (root25 / "TripA" / "DSC0001.ARW.xmp").write_bytes(b"xmp1")

            (root26 / "TripA" / "DJI_0001.DNG").write_bytes(b"dng2")
            (root26 / "TripA" / "DJI_0001.MP4").write_bytes(b"mp4")
            (root26 / "2026-08-01" / "DSC0003.JPG").write_bytes(b"jpg3")

            cache_path = td / "cache.json"
            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")

            def fake_exif_batch(_et, paths):
                res = []
                for p in paths:
                    name = Path(p).name.upper()
                    if name == "DSC0001.JPG":
                        res.append({
                            "ft": "JPEG", "mk": "SONY", "md": "ILCE-6400",
                            "lm": "Viltrox 56mm F1.7 E", "li": "", "ln": "", "ls": "",
                            "fl": 56.0, "fl35": 84.0, "w": 6000, "h": 4000, "or": 1,
                            "dt": "2025-05-10", "hr": 18, "ts": 1746871200.0, "sub": 0,
                            "dm": "single", "sq": 0, "bu": "", "rt": 0, "pk": 0,
                        })
                    elif name == "DSC0001.ARW":
                        res.append({
                            "ft": "ARW", "mk": "SONY", "md": "ILCE-6400",
                            "lm": "Viltrox 56mm F1.7 E", "li": "", "ln": "", "ls": "",
                            "fl": 56.0, "fl35": 84.0, "w": 6000, "h": 4000, "or": 1,
                            "dt": "2025-05-10", "hr": 18, "ts": 1746871200.0, "sub": 0,
                            "dm": "single", "sq": 0, "bu": "", "rt": 0, "pk": 0,
                        })
                    elif name == "DSC0001.ARW.XMP":
                        res.append({
                            "ft": "XMP", "mk": "", "md": "", "lm": "", "li": "", "ln": "", "ls": "",
                            "fl": None, "fl35": None, "w": None, "h": None, "or": None,
                            "dt": None, "hr": None, "ts": None, "sub": 0,
                            "dm": "", "sq": 0, "bu": "", "rt": 5, "pk": 1,
                        })
                    elif name == "DJI_0001.DNG":
                        res.append({
                            "ft": "DNG", "mk": "DJI", "md": "PP-101",
                            "lm": "6.5 mm f/2.0", "li": "", "ln": "", "ls": "",
                            "fl": 6.5, "fl35": 20.0, "w": 4000, "h": 3000, "or": 1,
                            "dt": "2026-02-01", "hr": 7, "ts": 1769900400.0, "sub": 0,
                            "dm": "", "sq": 0, "bu": "", "rt": 3, "pk": 0,
                        })
                    else:
                        res.append({
                            "ft": "JPEG", "mk": "SONY", "md": "ILCE-6400",
                            "lm": "", "li": "</script><script>alert(1)</script>", "ln": "", "ls": "",
                            "fl": 50.0, "fl35": 75.0, "w": 6000, "h": 4000, "or": 6,
                            "dt": "2026-08-01", "hr": 19, "ts": 1785582000.0, "sub": 0,
                            "dm": "single", "sq": 0, "bu": "", "rt": 0, "pk": 0,
                        })
                return res

            with mock.patch("src.exif_scanner._run_exiftool_batch", side_effect=fake_exif_batch) as m_et:
                ds1 = scan_libraries(
                    photo_roots=[root25, root26],
                    exiftool_path="exiftool",
                    normalizer=norm,
                    cache_path=cache_path,
                    use_cache=True,
                    use_db=False,
                    lang="en",
                )
                self.assertEqual(m_et.call_count, 1)
                self.assertEqual(ds1["health"]["logical_photos"], 3)
                self.assertEqual(ds1["health"]["deduped_pairs"], 1)
                self.assertEqual(ds1["health"]["skipped_videos"], 1)

                outings = {p["outing"] for p in ds1["photos"]}
                self.assertIn("2025/TripA", outings)
                self.assertIn("2026/TripA", outings)
                self.assertIn("2026-08-01", outings)

                gimbal_photos = [p for p in ds1["photos"] if p["camera"] == "DJI Osmo Pocket 3"]
                self.assertEqual(len(gimbal_photos), 1)
                self.assertEqual(gimbal_photos[0]["gear_type"], "gimbal")

                m_et.reset_mock()
                ds2 = scan_libraries(
                    photo_roots=[root25, root26],
                    exiftool_path="exiftool",
                    normalizer=norm,
                    cache_path=cache_path,
                    use_cache=True,
                    use_db=False,
                    lang="en",
                )
                self.assertEqual(m_et.call_count, 0)
                self.assertEqual(ds2["health"]["logical_photos"], 3)

                out_html = td / "report.html"
                build_html_report(ds1, PROJECT_ROOT / "templates" / "report_template.html", out_html, default_lang="zh")
                html_text = out_html.read_text(encoding="utf-8")

                self.assertIn('id="yearSelect"', html_text)
                self.assertIn('id="monthSelect"', html_text)
                self.assertIn('id="btnBurstFold"', html_text)
                self.assertIn('id="quadModeSeg"', html_text)
                self.assertIn('id="quadFilterSeg"', html_text)
                self.assertIn('id="quadLegend"', html_text)
                self.assertIn('shortLensLabel', html_text)
                self.assertIn('id="timelineSortSeg"', html_text)
                self.assertIn('id="timelineChart"', html_text)
                self.assertIn('computeLensServiceStats', html_text)
                self.assertNotIn('id="outingSearch"', html_text)
                self.assertNotIn('id="apertureChart"', html_text)
                self.assertNotRegex(html_text, r"https?://")
                self.assertNotIn("</script><script>alert(1)</script>", html_text)
                self.assertIn("<\\/script>", html_text)

                node = shutil.which("node")
                if node:
                    m = re.search(r"<script>\n(.*?)\n</script>", html_text, re.S)
                    self.assertIsNotNone(m)
                    js_file = td / "check.js"
                    js_file.write_text(m.group(1), encoding="utf-8")
                    proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_pick_folder_recognition_dedups_copies_and_marks_picks(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            outing = td / "2026" / "05-Kyoto"
            pick_dir = outing / "精选"
            pick_dir.mkdir(parents=True)

            # A001: RAW in outing + edited JPG copied into 精选 -> counts once and marked pick=1
            (outing / "A001.ARW").write_bytes(b"arw1")
            (pick_dir / "A001-Edit.JPG").write_bytes(b"jpg1")
            # A002: moved exclusively into 精选 -> kept as 1 logical photo and marked pick=1
            (pick_dir / "A002.JPG").write_bytes(b"jpg2")
            # A003: ordinary non-picked shot
            (outing / "A003.JPG").write_bytes(b"jpg3")

            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")

            def fake_batch(_et, paths):
                return [
                    {
                        "ft": "ARW" if str(p).upper().endswith(".ARW") else "JPEG",
                        "mk": "SONY", "md": "ILCE-7M4",
                        "lm": "FE 35mm F1.4 GM", "li": "", "ln": "", "ls": "",
                        "fl": 35.0, "fl35": 35.0, "w": 6000, "h": 4000, "or": 1,
                        "dt": "2026-05-03", "hr": 17, "ts": 1777800000.0, "sub": 0,
                        "dm": "single", "sq": 0, "bu": "", "rt": 0, "pk": 0,
                    }
                    for p in paths
                ]

            with mock.patch("src.exif_scanner._run_exiftool_batch", side_effect=fake_batch):
                ds = scan_libraries(
                    photo_roots=[td / "2026"],
                    exiftool_path="exiftool",
                    normalizer=norm,
                    use_cache=False,
                    use_db=False,
                    lang="en",
                )

            self.assertEqual(ds["health"]["logical_photos"], 3)
            self.assertEqual(ds["health"]["rated_photos"], 2)
            self.assertIn("Pick Folders (2)", ds["health"]["db_sources"])
            by_stem = {p["stem"]: p for p in ds["photos"]}
            self.assertEqual(by_stem["a001"]["pick"], 1)
            self.assertEqual(by_stem["a002"]["pick"], 1)
            self.assertEqual(by_stem["a002"]["outing"], "05-Kyoto")
            self.assertEqual(by_stem["a003"]["pick"], 0)

    def test_fnumber_and_iso_extraction_payload_and_template(self):
        rec = _compact_exif_record({
            "FileType": "ARW",
            "Make": "SONY",
            "Model": "ILCE-7M4",
            "LensModel": "FE 35mm F1.4 GM",
            "FocalLength": 35.0,
            "FocalLengthIn35mmFormat": 35.0,
            "FNumber": 1.4,
            "ISO": 3200,
            "DateTimeOriginal": "2026:11:10 21:15:00",
        })
        self.assertEqual(rec["fn"], 1.4)
        self.assertEqual(rec["iso"], 3200)

        ds = {
            "photos": [
                {
                    "date": "2026-11-10", "hour": 21, "ts": 1.0, "has_sub": 0,
                    "stem": "n1", "drive_mode": "single", "seq": 0, "burst_uuid": "",
                    "outing": "Night", "root": "Photos", "camera": "Sony α7 IV",
                    "lens": "FE 35mm F1.4 GM", "gear_type": "camera",
                    "fl35": 35.0, "fl_phys": 35.0, "fnum": 1.4, "iso": 3200,
                    "rating": 5, "pick": 1, "orient": "L", "burst_rep": 1,
                    "burst_rating": 5, "burst_pick": 1,
                }
            ],
            "health": {"logical_photos": 1, "rated_photos": 1},
        }
        payload = build_report_payload(ds)
        self.assertEqual(len(payload["rows"][0]), 16)
        self.assertEqual(payload["rows"][0][14], 1.4)
        self.assertEqual(payload["rows"][0][15], 3200)

        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "exp.html"
            build_html_report(ds, PROJECT_ROOT / "templates" / "report_template.html", out_html, default_lang="zh")
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("fstopBucketId", html_text)
            self.assertIn("summarizeExposure", html_text)
            self.assertNotIn('id="apertureChart"', html_text)
            node = shutil.which("node")
            if node:
                m = re.search(r"<script>\n(.*?)\n</script>", html_text, re.S)
                self.assertIsNotNone(m)
                js_file = Path(tmp) / "exp_check.js"
                js_file.write_text(m.group(1), encoding="utf-8")
                proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_unrated_report_picks_most_shot_lens_and_includes_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ds = {
                "photos": [
                    {
                        "date": "2026-05-01", "hour": 10, "ts": 1.0, "has_sub": 0,
                        "stem": "a1", "drive_mode": "single", "seq": 0, "burst_uuid": "",
                        "outing": "Trip1", "root": "Photos", "camera": "Sony α7 IV",
                        "lens": "Seldom 85mm", "gear_type": "camera", "fl35": 85.0, "fl_phys": 85.0,
                        "rating": 0, "pick": 0, "orient": "L", "burst_rep": 1, "burst_rating": 0, "burst_pick": 0,
                    },
                    {
                        "date": "2026-05-02", "hour": 11, "ts": 2.0, "has_sub": 0,
                        "stem": "b1", "drive_mode": "single", "seq": 0, "burst_uuid": "",
                        "outing": "Trip1", "root": "Photos", "camera": "Sony α7 IV",
                        "lens": "Main 35mm", "gear_type": "camera", "fl35": 35.0, "fl_phys": 35.0,
                        "rating": 0, "pick": 0, "orient": "L", "burst_rep": 1, "burst_rating": 0, "burst_pick": 0,
                    },
                    {
                        "date": "2026-05-02", "hour": 12, "ts": 3.0, "has_sub": 0,
                        "stem": "b2", "drive_mode": "single", "seq": 0, "burst_uuid": "",
                        "outing": "Trip1", "root": "Photos", "camera": "Sony α7 IV",
                        "lens": "Main 35mm", "gear_type": "camera", "fl35": 35.0, "fl_phys": 35.0,
                        "rating": 0, "pick": 0, "orient": "L", "burst_rep": 1, "burst_rating": 0, "burst_pick": 0,
                    },
                ],
                "health": {"logical_photos": 3, "rated_photos": 0, "deduped_pairs": 0, "burst_folded_shots": 0},
            }
            out_html = td / "unrated_report.html"
            build_html_report(ds, PROJECT_ROOT / "templates" / "report_template.html", out_html, default_lang="zh")
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn('id="unratedBanner"', html_text)
            self.assertIn("kpiTopLens", html_text)
            self.assertNotRegex(html_text, r"https?://")

            node = shutil.which("node")
            if node:
                scripts = re.findall(r"<script>\n(.*?)\n</script>", html_text, re.S)
                self.assertTrue(scripts)
                script_body = max(scripts, key=len)
                idx = script_body.index("function fmtFnum(")
                end_idx = script_body.index("function renderKPIs(")
                snippet = (
                    "const DATA = "
                    + json.dumps(build_report_payload(ds), ensure_ascii=False)
                    + ";\nconst state = { thresh: 1, burstFold: true };\n"
                    + "function effRating(r){return state.burstFold?r[12]:r[8];}\n"
                    + "function effPick(r){return state.burstFold?r[13]:r[9];}\n"
                    + "function isKeeper(r,th){return effRating(r)>=th||effPick(r)===1;}\n"
                    + script_body[idx:end_idx]
                    + "\nconst res = computeStats(DATA.rows);\n"
                    + "console.log(DATA.lenses[res.mvpLens.idx].name + ':' + res.mvpLens.shots);\n"
                )
                run_js = td / "mvp_check.js"
                run_js.write_text(snippet, encoding="utf-8")
                proc = subprocess.run([node, str(run_js)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                self.assertEqual(proc.stdout.strip(), "Main 35mm:2")

                exp_idx = script_body.index("const POSTER_THEMES")
                exp_end = script_body.index("let lastPosterRender")
                poster_js = (
                    "const DATA = "
                    + json.dumps(build_report_payload(ds), ensure_ascii=False)
                    + ";\nconst state = { year: '2026', month: 'ALL', outing: 'ALL', gear: 'ALL', thresh: 1, burstFold: true, lensIdx: null, dateStr: null, lang: 'zh', theme: 'dark' };\n"
                    + "function tr(k, ...a){ return k; }\n"
                    + "function lensDisplay(i){ return DATA.lenses[i].name; }\n"
                    + "function effRating(r){return state.burstFold?r[12]:r[8];}\n"
                    + "function effPick(r){return state.burstFold?r[13]:r[9];}\n"
                    + "function isKeeper(r,th){return effRating(r)>=th||effPick(r)===1;}\n"
                    + "function gearFilterCode(g){return -1;}\n"
                    + "function getFilteredRows(){return DATA.rows;}\n"
                    + "const STD_BUCKETS = [{id:'ultra',max:20},{id:'wide',max:30},{id:'street',max:44},{id:'std',max:64},{id:'port',max:115},{id:'tele',max:250},{id:'super',max:Infinity}];\n"
                    + "function focalBucketId(mm){for(let i=0;i<STD_BUCKETS.length;i++){if(mm<=STD_BUCKETS[i].max)return STD_BUCKETS[i].id;}return 'super';}\n"
                    + script_body[idx:end_idx]
                    + "\n"
                    + script_body[script_body.index("function computeLensServiceStats("):script_body.index("function renderQuadrant(")]
                    + "\n"
                    + script_body[script_body.index("function buildPersonaSummary("):script_body.index("function renderWrapped(")]
                    + "\nconst fakeCtx = { scale(){}, save(){}, restore(){}, clip(){}, fillRect(){}, createRadialGradient(){return{addColorStop(){}};}, beginPath(){}, moveTo(){}, lineTo(){}, stroke(){}, arc(){}, arcTo(){}, closePath(){}, fill(){}, measureText(s){return{width:String(s).length*14};}, fillText(){}, set textAlign(v){}, set font(v){}, set fillStyle(v){}, set strokeStyle(v){}, set lineWidth(v){} };\n"
                    + "const document = { createElement(){ return { width:0, height:0, getContext(){ return fakeCtx; } }; } };\n"
                    + script_body[exp_idx:exp_end]
                    + "\nconst meta = computePosterMeta(DATA.rows);\n"
                    + "const r1 = renderPosterToCanvas({ theme: 'bw_dark', page: 'p1' });\n"
                    + "const r2 = renderPosterToCanvas({ theme: 'bw_light', page: 'p2' });\n"
                    + "console.log([meta.yearSpan, meta.peakBin.id, meta.bestLens.name, meta.worstLens.name, meta.longestLens.name, meta.camList.length, r1.canvas.width, r1.canvas.height, r2.page].join(':'));\n"
                )
                poster_js_file = td / "poster_check.js"
                poster_js_file.write_text(poster_js, encoding="utf-8")
                p2 = subprocess.run([node, str(poster_js_file)], capture_output=True, text=True)
                self.assertEqual(p2.returncode, 0, msg=p2.stderr)
                self.assertEqual(p2.stdout.strip(), "2026:street:Main 35mm:Seldom 85mm:Main 35mm:1:2160:2880:p2")

    def test_single_root_year_archive_unwraps_outings_and_disambiguates_collisions(self):
        self.assertEqual(_resolve_outing_parts(()), (None, ""))
        self.assertEqual(_resolve_outing_parts(("2025",)), ("2025", ""))
        self.assertEqual(_resolve_outing_parts(("2025", "05-Kyoto", "RAW")), ("05-Kyoto", "2025"))
        self.assertEqual(_resolve_outing_parts(("2025年", "川西")), ("川西", "2025年"))
        self.assertEqual(_resolve_outing_parts(("2025-05", "RAW")), ("2025-05", ""))

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Photos"
            (archive / "2025" / "05-Kyoto").mkdir(parents=True)
            (archive / "2025" / "SpringTrip").mkdir(parents=True)
            (archive / "2026" / "SpringTrip").mkdir(parents=True)
            (archive / "2024").mkdir(parents=True)
            (archive / "loose.jpg").write_bytes(b"loose")

            (archive / "2025" / "05-Kyoto" / "A.JPG").write_bytes(b"a")
            (archive / "2025" / "SpringTrip" / "B.JPG").write_bytes(b"b")
            (archive / "2026" / "SpringTrip" / "C.JPG").write_bytes(b"c")
            (archive / "2024" / "D.JPG").write_bytes(b"d")

            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")

            def fake_batch(_et, paths):
                res = []
                for p in paths:
                    fn = Path(p).name.upper()
                    dt = "2025-05-01" if fn in ("A.JPG", "B.JPG") else ("2026-04-01" if fn == "C.JPG" else "2024-09-09")
                    res.append({
                        "ft": "JPEG", "mk": "SONY", "md": "ILCE-7M4",
                        "lm": "FE 35mm F1.4 GM", "li": "", "ln": "", "ls": "",
                        "fl": 35.0, "fl35": 35.0, "w": 7008, "h": 4672, "or": 1,
                        "dt": dt, "hr": 16, "ts": 1746000000.0, "sub": 0,
                        "dm": "single", "sq": 0, "bu": "", "rt": 4, "pk": 0,
                    })
                return res

            with mock.patch("src.exif_scanner._run_exiftool_batch", side_effect=fake_batch):
                ds = scan_libraries(
                    photo_roots=[archive],
                    exiftool_path="exiftool",
                    normalizer=norm,
                    use_cache=False,
                    use_db=False,
                    lang="en",
                )

            outings = {p["outing"] for p in ds["photos"]}
            self.assertEqual(
                outings,
                {"05-Kyoto", "2025/SpringTrip", "2026/SpringTrip", "2024", "2024-09-09"},
            )

    def test_real_exiftool_on_workspace_sample(self):
        et = resolve_exiftool(project_root=PROJECT_ROOT)
        sample_dir = Path(r"d:\Windows\文档\2026\2026-01-01")
        if not et or not sample_dir.is_dir():
            self.skipTest("ExifTool or sample workspace not present")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            sub = td / "2026-01-01"
            sub.mkdir()
            for fn in ("DJI_20260101115854_0562_D.DNG", "DSC00004.JPG"):
                src = sample_dir / fn
                if src.is_file():
                    shutil.copy2(src, sub / fn)
            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")
            ds = scan_libraries([td], et, norm, use_cache=False, use_db=False, lang="en")
            self.assertEqual(ds["health"]["logical_photos"], 2)
            payload = build_report_payload(ds)
            self.assertEqual(len(payload["rows"]), 2)
            self.assertEqual(len(payload["rows"][0]), 16)


class TestAppPaths(unittest.TestCase):
    def test_source_mode_uses_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(sys, "frozen", False, create=True):
                self.assertFalse(is_frozen())
                self.assertEqual(get_resource_dir(root), root.resolve())
                self.assertEqual(get_app_data_dir(root), root.resolve())
                self.assertEqual(get_output_dir(root), (root / "output").resolve())
                self.assertEqual(get_config_path(root), (root / "config.local.json").resolve())
                self.assertEqual(get_cache_path(root), (root / "cache" / "exif_cache.json").resolve())
                self.assertEqual(get_aliases_path(root), (root / "gear_aliases.json").resolve())
                self.assertEqual(get_template_path(root), (root / "templates" / "report_template.html").resolve())
                self.assertEqual(get_user_tools_dir(root), (root / "tools").resolve())

    def test_frozen_mode_separates_bundle_from_writable_user_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            bundle = td / "bundle"
            exe_dir = td / "LensNote.app" / "Contents" / "MacOS"
            res_tools = td / "LensNote.app" / "Contents" / "Resources" / "tools"
            home = td / "home"
            (home / "Documents").mkdir(parents=True)
            exe_dir.mkdir(parents=True)
            res_tools.mkdir(parents=True)

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(bundle), create=True),
                mock.patch.object(sys, "executable", str(exe_dir / "LensNote")),
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("pathlib.Path.home", return_value=home),
            ):
                self.assertTrue(is_frozen())
                self.assertEqual(get_resource_dir(), bundle.resolve())
                self.assertEqual(
                    get_app_data_dir(),
                    (home / "Library" / "Application Support" / "lens-note").resolve(),
                )
                self.assertEqual(
                    get_user_aliases_path(),
                    (home / "Library" / "Application Support" / "lens-note" / "user_aliases.json").resolve(),
                )
                self.assertEqual(get_output_dir(), (home / "Documents" / "lens-note").resolve())
                tools_dirs = get_tools_search_dirs()
                self.assertIn(res_tools.resolve(), tools_dirs)
                self.assertIn((bundle / "tools").resolve(), tools_dirs)

    def test_frozen_windows_and_linux_user_data_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            local_app = td / "LocalAppData"
            xdg_data = td / "xdg_data"
            home = td / "home"
            (home / "Documents").mkdir(parents=True)
            exe_path = td / "dist" / "LensNote.exe"
            exe_path.parent.mkdir(parents=True)

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(td / "_internal"), create=True),
                mock.patch.object(sys, "executable", str(exe_path)),
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}),
                mock.patch("pathlib.Path.home", return_value=home),
            ):
                self.assertEqual(get_app_data_dir(), (local_app / "lens-note").resolve())
                self.assertEqual(get_user_tools_dir(), (local_app / "lens-note" / "tools").resolve())
                self.assertEqual(get_output_dir(), (home / "Documents" / "lens-note").resolve())

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(td / "_internal"), create=True),
                mock.patch.object(sys, "executable", str(td / "dist" / "LensNote")),
                mock.patch.object(sys, "platform", "linux"),
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg_data)}),
                mock.patch("pathlib.Path.home", return_value=home),
            ):
                self.assertEqual(get_app_data_dir(), (xdg_data / "lens-note").resolve())


class TestCrossPlatformExifToolAndProgress(unittest.TestCase):
    def test_resolve_exiftool_checks_frozen_resources_and_homebrew(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            exe_dir = td / "LensNote.app" / "Contents" / "MacOS"
            res_tools = td / "LensNote.app" / "Contents" / "Resources" / "tools"
            exe_dir.mkdir(parents=True)
            res_tools.mkdir(parents=True)
            bundled_et = res_tools / "exiftool"
            bundled_et.write_text("#!/usr/bin/env perl\n", encoding="utf-8")

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(td / "bundle"), create=True),
                mock.patch.object(sys, "executable", str(exe_dir / "LensNote")),
                mock.patch.object(sys, "platform", "darwin"),
            ):
                resolved = resolve_exiftool(project_root=td / "empty_proj")
                self.assertEqual(resolved, str(bundled_et.resolve()))

            # Also verify Homebrew fallback path when no local/bundled ExifTool exists
            with (
                mock.patch.object(sys, "frozen", False, create=True),
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("src.exiftool_setup.shutil.which", return_value=None),
                mock.patch("src.exiftool_setup.SIBLING_TOOLKIT_EXIFTOOL", td / "nonexistent"),
                mock.patch("pathlib.Path.home", return_value=td / "nohome"),
            ):
                orig_is_file = Path.is_file

                def fake_is_file(self_p: Path) -> bool:
                    if str(self_p).replace("\\", "/") == "/opt/homebrew/bin/exiftool":
                        return True
                    return orig_is_file(self_p)

                with mock.patch("pathlib.Path.is_file", fake_is_file):
                    hb = resolve_exiftool(project_root=td / "empty_proj")
                    self.assertIsNotNone(hb)
                    self.assertIn("homebrew", hb.replace("\\", "/"))

    def test_install_exiftool_posix_targz_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            tar_path = td / "Image-ExifTool-13.00.tar.gz"
            src_root = td / "src_tar" / "Image-ExifTool-13.00"
            (src_root / "lib" / "Image").mkdir(parents=True)
            (src_root / "exiftool").write_text("#!/usr/bin/env perl\nprint '13.00';\n", encoding="utf-8")
            (src_root / "lib" / "Image" / "ExifTool.pm").write_text("package Image::ExifTool;\n1;\n", encoding="utf-8")
            with tarfile.open(tar_path, "w:gz") as tf:
                tf.add(src_root, arcname="Image-ExifTool-13.00")

            target_dir = td / "out_tools"
            logs: list[str] = []
            fake_proc = mock.Mock(returncode=0, stdout="13.00\n", stderr="")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("src.exiftool_setup.os.chmod") as m_chmod,
                mock.patch("src.exiftool_setup.subprocess.run", return_value=fake_proc),
            ):
                installed = install_exiftool(
                    target_dir=target_dir,
                    zip_path=str(tar_path),
                    lang="en",
                    progress_callback=logs.append,
                )

            self.assertEqual(installed, str((target_dir / "exiftool").resolve()))
            self.assertTrue((target_dir / "exiftool").is_file())
            self.assertTrue((target_dir / "lib" / "Image" / "ExifTool.pm").is_file())
            m_chmod.assert_any_call(target_dir / "exiftool", 0o755)
            self.assertTrue(any("13.00" in msg for msg in logs))

    def test_install_exiftool_fails_when_ver_check_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            tar_path = td / "Image-ExifTool-13.00.tar.gz"
            src_root = td / "src_tar" / "Image-ExifTool-13.00"
            (src_root / "lib" / "Image").mkdir(parents=True)
            (src_root / "exiftool").write_text("#!/usr/bin/env perl\n", encoding="utf-8")
            (src_root / "lib" / "Image" / "ExifTool.pm").write_text("package Image::ExifTool;\n1;\n", encoding="utf-8")
            with tarfile.open(tar_path, "w:gz") as tf:
                tf.add(src_root, arcname="Image-ExifTool-13.00")

            target_dir = td / "out_tools"
            fake_proc = mock.Mock(returncode=127, stdout="", stderr="perl: not found")
            with (
                mock.patch.object(sys, "platform", "linux"),
                mock.patch("src.exiftool_setup.os.chmod"),
                mock.patch("src.exiftool_setup.subprocess.run", return_value=fake_proc),
            ):
                installed = install_exiftool(target_dir=target_dir, zip_path=str(tar_path), lang="en")
            self.assertIsNone(installed)

    def test_windows_subprocess_uses_create_no_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "a.jpg"
            img.write_bytes(b"jpg")
            fake_proc = mock.Mock(returncode=0, stdout="[]")
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch("src.exif_scanner.subprocess.CREATE_NO_WINDOW", 0x08000000, create=True),
                mock.patch("src.exif_scanner.subprocess.run", return_value=fake_proc) as m_run,
            ):
                _run_exiftool_batch("exiftool.exe", [str(img)])
            self.assertEqual(m_run.call_count, 1)
            self.assertEqual(m_run.call_args.kwargs.get("creationflags"), 0x08000000)

    def test_scan_libraries_emits_progress_callbacks(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            root = td / "2026"
            (root / "Trip").mkdir(parents=True)
            (root / "Trip" / "IMG_0001.JPG").write_bytes(b"jpg")
            (root / "Trip" / "IMG_0002.JPG").write_bytes(b"jpg")

            def fake_batch(_et, paths):
                return [
                    {
                        "ft": "JPEG",
                        "mk": "Sony",
                        "md": "ILCE-6700",
                        "lm": "FE 35mm F1.8",
                        "fl": 35.0,
                        "fl35": 52.0,
                        "dt": "2026-06-01",
                        "hr": 10,
                        "ts": 1780279200.0 + i,
                        "sub": 0,
                        "dm": "single",
                        "sq": 0,
                        "bu": "",
                        "rt": 4 if i == 0 else 0,
                        "pk": 0,
                    }
                    for i, _ in enumerate(paths)
                ]

            events: list[dict] = []
            norm = GearNormalizer(PROJECT_ROOT / "gear_aliases.json")
            with mock.patch("src.exif_scanner._run_exiftool_batch", side_effect=fake_batch):
                scan_libraries(
                    photo_roots=[root],
                    exiftool_path="exiftool",
                    normalizer=norm,
                    use_cache=False,
                    use_db=False,
                    lang="en",
                    progress_callback=events.append,
                )

            stages = [e["stage"] for e in events]
            self.assertIn("walk_start", stages)
            self.assertIn("walk_done", stages)
            self.assertIn("cache_hit", stages)
            self.assertIn("exif_progress", stages)
            self.assertEqual(stages[-1], "done")
            ex_ev = [e for e in events if e["stage"] == "exif_progress"][-1]
            self.assertEqual(ex_ev["done"], 2)
            self.assertEqual(ex_ev["total"], 2)


class TestGuiHelpers(unittest.TestCase):
    def test_merge_dropped_folders_dedups_and_ignores_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            d1 = td / "2025"
            d2 = td / "2026"
            f1 = td / "note.txt"
            missing = td / "does_not_exist"
            d1.mkdir()
            d2.mkdir()
            f1.write_text("hi", encoding="utf-8")

            existing = [str(d1.resolve())]
            merged, added, skipped = merge_dropped_folders(
                existing,
                [str(d1), str(d2), str(f1), str(missing), str(d2)],
            )
            self.assertEqual(added, 1)
            self.assertEqual(skipped, 4)
            self.assertEqual(merged, [str(d1.resolve()), str(d2.resolve())])

    def test_parse_exclude_text_and_latest_report(self):
        self.assertEqual(parse_exclude_text("backups, clip，Cache , "), ["backups", "clip", "Cache"])
        self.assertEqual(parse_exclude_text(""), [])

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            out_dir = td / "output"
            out_dir.mkdir()
            r25 = td / "2025"
            r26 = td / "2026"
            r25.mkdir()
            r26.mkdir()

            other = out_dir / "old_lens-note.html"
            exact = out_dir / "2025_2026_lens-note.html"
            other.write_text("<html>old</html>", encoding="utf-8")
            exact.write_text("<html>exact</html>", encoding="utf-8")
            os.utime(exact, (1000, 1000))
            os.utime(other, (2000, 2000))

            saved = list_saved_reports(out_dir)
            self.assertEqual([e["title"] for e in saved], ["old", "2025_2026"])
            self.assertRegex(saved[0]["mtime_str"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
            self.assertTrue(saved[0]["size_str"].endswith(("KB", "MB")))
            self.assertEqual(len(list_saved_reports(out_dir, limit=1)), 1)

            self.assertEqual(find_latest_report(out_dir, [r25, r26]), exact)
            exact.unlink()
            self.assertEqual(find_latest_report(out_dir, [r25, r26]), other)

    def test_format_gui_summary_zh_and_en(self):
        health = {
            "logical_photos": 120,
            "deduped_pairs": 45,
            "rated_photos": 30,
            "elapsed_sec": 1.25,
        }
        out_p = Path("output/2026_lens-note.html")
        zh_text = format_gui_summary(health, out_p, "zh")
        en_text = format_gui_summary(health, out_p, "en")
        self.assertIn("120", zh_text)
        self.assertIn("45", zh_text)
        self.assertIn("25.0%", zh_text)
        self.assertIn("2026_lens-note.html", zh_text)
        self.assertIn("120", en_text)
        self.assertIn("25.0%", en_text)
        self.assertIn("2026_lens-note.html", en_text)

        diag_ok, warn_ok = format_scan_diagnostics(
            {"db_sources": ["Lightroom Classic (42)"], "burst_folded_shots": 15, "skipped_videos": 3},
            use_db=True,
            lang="zh",
        )
        self.assertFalse(warn_ok)
        self.assertIn("Lightroom Classic (42)", diag_ok)
        self.assertIn("15", diag_ok)
        self.assertIn("3", diag_ok)

        diag_warn, warn_flag = format_scan_diagnostics(
            {"logical_photos": 100, "rated_photos": 0, "lock_warnings": ["LR locked"], "unknown_lens": 7},
            use_db=True,
            lang="en",
        )
        self.assertTrue(warn_flag)
        self.assertIn("Lightroom lock", diag_warn)
        self.assertIn("7 unknown lens", diag_warn)

    def test_gui_import_guard_when_pyside6_missing(self):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "PySide6" or name.startswith("PySide6."):
                raise ImportError("PySide6 not installed")
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch("builtins.__import__", side_effect=fake_import):
            with self.assertRaises(ImportError):
                launch_qt_gui()

    def test_install_worker_emits_empty_on_exception(self):
        from src.gui_qt import run_install_exiftool_task

        logs: list[str] = []
        done_vals: list[str] = []

        def boom_install(**_kwargs):
            raise PermissionError("read-only tools directory")

        run_install_exiftool_task(
            install_fn=boom_install,
            target_dir=Path("tools"),
            lang="en",
            on_log=logs.append,
            on_done=done_vals.append,
        )
        self.assertEqual(done_vals, [""])
        self.assertTrue(any("read-only" in msg for msg in logs))

    def test_theme_presets_include_bw_and_auto_resolution(self):
        for key in ("bw_light", "bw_dark", "slate_blue", "daylight_blue", "amber_dark"):
            self.assertIn(key, THEMES)
            qss = build_theme_qss(THEMES[key])
            self.assertIn(THEMES[key]["bg"], qss)
            self.assertIn(THEMES[key]["accent"], qss)

        p_light = resolve_theme_palette("auto", system_is_dark=False)
        p_dark = resolve_theme_palette("auto", system_is_dark=True)
        self.assertEqual(p_light["key"], "bw_light")
        self.assertEqual(p_dark["key"], "bw_dark")
        self.assertFalse(p_light["is_dark"])
        self.assertTrue(p_dark["is_dark"])

    def test_qt_main_window_offscreen(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("PySide6 not installed in test environment")

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            p1 = td / "2026"
            p1.mkdir()
            from PySide6.QtWidgets import QApplication
            from src.gui_qt import LensNoteMainWindow

            app = QApplication.instance() or QApplication([])
            win = LensNoteMainWindow(
                initial_roots=[str(p1)],
                project_root=td,
                config_loader=lambda: {"PhotoRoots": [], "ExcludeFolders": ["tmp"], "Lang": "zh"},
                config_saver=lambda *_: None,
            )
            self.assertEqual(win.photo_roots, [str(p1.resolve())])
            win.show()
            app.processEvents()
            pm = win.grab()
            self.assertFalse(pm.isNull())
            win.toggle_language()
            app.processEvents()
            self.assertEqual(win.lang, "en")

            out_dir = td / "output"
            out_dir.mkdir(exist_ok=True)
            rep1 = out_dir / "Kyoto_lens-note.html"
            rep2 = out_dir / "2026_lens-note.html"
            rep1.write_text("<html>1</html>", encoding="utf-8")
            rep2.write_text("<html>2</html>", encoding="utf-8")
            opened: list[Path] = []
            win.open_browser_fn = opened.append
            win._refresh_last_report_state()
            app.processEvents()
            actions = win.history_menu.actions()
            self.assertGreaterEqual(len(actions), 4)
            actions[0].trigger()
            self.assertEqual(len(opened), 1)

            win._on_scan_done(
                {
                    "logical_photos": 180,
                    "deduped_pairs": 40,
                    "rated_photos": 36,
                    "elapsed_sec": 0.45,
                    "db_sources": ["Lightroom Classic (36)"],
                    "lock_warnings": ["LR locked"],
                    "unknown_lens": 5,
                    "skipped_videos": 4,
                },
                str(rep1),
            )
            app.processEvents()
            self.assertTrue(win.diag_frame.isVisible())
            self.assertTrue(win.diag_frame.property("warn"))
            self.assertIn("Lightroom", win.diag_label.text())

            dlg = win._build_alias_dialog()
            self.assertIsNotNone(dlg)
            dlg.close()

            cat_dlg = win._build_catalogs_dialog()
            self.assertIsNotNone(cat_dlg)
            cat_dlg.close()

            for th in ("bw_light", "bw_dark", "slate_blue", "auto"):
                win.set_theme(th)
                app.processEvents()
                self.assertEqual(win.theme_key, th)
                self.assertFalse(win.grab().isNull())
            win.close()
            app.processEvents()

    def test_main_window_switches_to_gear_ledger_page_and_propagates_theme_lang(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from src.gui_qt import LensNoteMainWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            win = LensNoteMainWindow(
                initial_roots=[],
                project_root=td,
                config_loader=lambda: {"PhotoRoots": [], "ExcludeFolders": [], "Lang": "zh"},
                config_saver=lambda *_: None,
            )
            self.assertEqual(win.main_stack.currentIndex(), 0)
            win.nav_ledger_btn.click()
            app.processEvents()
            self.assertEqual(win.main_stack.currentIndex(), 1)
            self.assertTrue(win.nav_ledger_btn.isChecked())

            win.toggle_language()
            app.processEvents()
            self.assertEqual(win.ledger_page.lang, "en")

            win.set_theme("bw_light")
            app.processEvents()
            self.assertEqual(win.ledger_page._active_palette.get("key"), "bw_light")

            win.nav_scan_btn.click()
            app.processEvents()
            self.assertEqual(win.main_stack.currentIndex(), 0)
            win.close()
            app.processEvents()


class TestEntrypointAndSmoke(unittest.TestCase):
    def test_ensure_stdio_handles_none_streams(self):
        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            lens_note._ensure_stdio()
            print("windowed-safe-output")
            for stream in (sys.stdout, sys.stderr):
                if stream is not None and stream.name == os.devnull:
                    stream.close()

    def test_smoke_test_writes_status_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "smoke.json"
            fake_proc = mock.Mock(returncode=0, stdout="13.00\n", stderr="")
            with (
                mock.patch("lens_note.resolve_exiftool", return_value="exiftool"),
                mock.patch("lens_note.subprocess.run", return_value=fake_proc),
            ):
                rc = lens_note.main(["--smoke-test", str(out_json)])
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(payload["template_exists"])
            self.assertTrue(payload["gear_template_exists"])
            self.assertTrue(payload["aliases_exists"])
            self.assertTrue(payload["exiftool_ok"])
            self.assertEqual(payload["exiftool_version"], "13.00")
            self.assertIn("version", payload)

    def test_main_routes_frozen_positional_dirs_to_gui_and_source_to_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            photo_dir = Path(tmp) / "2026"
            photo_dir.mkdir()

            with (
                mock.patch("lens_note.is_frozen", return_value=True),
                mock.patch("lens_note.launch_qt_gui", return_value=0) as m_gui,
                mock.patch("lens_note.run_build") as m_build,
            ):
                rc = lens_note.main([str(photo_dir)])
            self.assertEqual(rc, 0)
            m_gui.assert_called_once()
            self.assertEqual(m_gui.call_args.kwargs.get("initial_roots"), [str(photo_dir)])
            m_build.assert_not_called()

            with (
                mock.patch("lens_note.is_frozen", return_value=False),
                mock.patch("lens_note.interactive_menu", return_value=0) as m_cli,
            ):
                rc_cli = lens_note.main(["--cli"])
            self.assertEqual(rc_cli, 0)
            m_cli.assert_called_once()

            with (
                mock.patch("lens_note.is_frozen", return_value=False),
                mock.patch("lens_note.launch_qt_gui", side_effect=ImportError("no PySide6")),
                mock.patch("lens_note.interactive_menu", return_value=0) as m_cli_fb,
            ):
                rc_fb = lens_note.main([])
            self.assertEqual(rc_fb, 0)
            m_cli_fb.assert_called_once()

    def test_start_bat_prefers_fast_py_launcher_and_exe_over_shims(self):
        bat_text = (PROJECT_ROOT / "Start-LensNote.bat").read_text(encoding="utf-8")
        py_pos = bat_text.find("where py")
        python_pos = bat_text.find("where python ")
        self.assertNotEqual(py_pos, -1, "Start-LensNote.bat should check py launcher")
        self.assertIn("pythonw.exe", bat_text)
        if python_pos != -1:
            self.assertLess(py_pos, python_pos, "Start-LensNote.bat must prefer py launcher before bare python shim")


class TestPackagingSpec(unittest.TestCase):
    def test_pyinstaller_spec_excludes_heavy_qt_and_bundles_assets(self):
        spec_path = PROJECT_ROOT / "scripts" / "lens_note.spec"
        self.assertTrue(spec_path.is_file(), "scripts/lens_note.spec missing")
        spec_text = spec_path.read_text(encoding="utf-8")
        self.assertIn("report_template.html", spec_text)
        self.assertIn("gear_report_template.html", spec_text)
        self.assertIn("gear_aliases.json", spec_text)
        for mod in (
            "PySide6.QtWebEngineCore",
            "PySide6.QtWebEngineWidgets",
            "PySide6.QtQuick",
            "PySide6.QtMultimedia",
            "tkinter",
        ):
            self.assertIn(mod, spec_text)

    def test_build_release_archive_names_and_exiftool_staging(self):
        from scripts.build_release import format_archive_name, stage_exiftool_tools

        self.assertEqual(format_archive_name("v1.1.0", "win32"), "lens-note-v1.1.0-windows-x64.zip")
        self.assertEqual(format_archive_name("v1.1.0", "darwin"), "lens-note-v1.1.0-macos-arm64.zip")
        self.assertEqual(format_archive_name("v1.1.0", "linux"), "lens-note-v1.1.0-linux-x64.tar.gz")

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            tar_path = td / "Image-ExifTool-13.00.tar.gz"
            src_root = td / "src_tar" / "Image-ExifTool-13.00"
            (src_root / "lib" / "Image").mkdir(parents=True)
            (src_root / "exiftool").write_text("#!/usr/bin/env perl\nprint '13.00';\n", encoding="utf-8")
            (src_root / "lib" / "Image" / "ExifTool.pm").write_text("package Image::ExifTool;\n1;\n", encoding="utf-8")
            with tarfile.open(tar_path, "w:gz") as tf:
                tf.add(src_root, arcname="Image-ExifTool-13.00")

            tools_dir = td / "staged_tools"
            fake_proc = mock.Mock(returncode=0, stdout="13.00\n", stderr="")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("src.exiftool_setup.os.chmod"),
                mock.patch("src.exiftool_setup.subprocess.run", return_value=fake_proc),
            ):
                resolved = stage_exiftool_tools(tools_dir, archive_path=str(tar_path))
            self.assertIsNotNone(resolved)
            self.assertTrue((tools_dir / "exiftool").is_file())
            self.assertTrue((tools_dir / "lib" / "Image" / "ExifTool.pm").is_file())

    def test_release_workflow_contains_matrix_and_smoke_test(self):
        wf_path = PROJECT_ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(wf_path.is_file(), ".github/workflows/release.yml missing")
        wf_text = wf_path.read_text(encoding="utf-8")
        for token in (
            "windows-latest",
            "macos-latest",
            "ubuntu-latest",
            "build_release.py",
            "SHA256SUMS.txt",
            "softprops/action-gh-release",
            "unittest discover",
        ):
            self.assertIn(token, wf_text)


class TestGearSnapshotAndPaths(unittest.TestCase):
    def test_gear_paths_respect_source_and_frozen_dirs(self) -> None:
        from src.app_paths import get_gear_ledger_path, get_gear_snapshot_path, get_gear_template_path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            with mock.patch("src.app_paths.is_frozen", return_value=False):
                self.assertEqual(get_gear_ledger_path(root), (root / "gear_ledger.json").resolve())
                self.assertEqual(get_gear_snapshot_path(root), (root / "gear_usage_snapshot.json").resolve())
                self.assertEqual(
                    get_gear_template_path(root),
                    (root / "templates" / "gear_report_template.html").resolve(),
                )

            bundle_dir = Path(tmp) / "bundle"
            app_data_dir = Path(tmp) / "appdata"
            with (
                mock.patch("src.app_paths.is_frozen", return_value=True),
                mock.patch("src.app_paths.get_app_data_dir", return_value=app_data_dir.resolve()),
                mock.patch("src.app_paths.get_resource_dir", return_value=bundle_dir.resolve()),
            ):
                self.assertEqual(get_gear_ledger_path(), (app_data_dir / "gear_ledger.json").resolve())
                self.assertEqual(get_gear_snapshot_path(), (app_data_dir / "gear_usage_snapshot.json").resolve())
                self.assertEqual(
                    get_gear_template_path(),
                    (bundle_dir / "templates" / "gear_report_template.html").resolve(),
                )

    def test_aggregate_snapshot_tracks_raw_folded_and_skips_empty_unknown(self) -> None:
        from src.exif_scanner import aggregate_gear_usage_snapshot

        photos = [
            {
                "date": "2026-05-01",
                "camera": "Sony A7M4",
                "lens": "Sony FE 35mm f/1.4 GM",
                "gear_type": "camera",
                "rating": 5,
                "pick": 0,
                "burst_rep": 1,
                "burst_rating": 5,
                "burst_pick": 0,
            },
            {
                "date": "2026-05-01",
                "camera": "Sony A7M4",
                "lens": "Sony FE 35mm f/1.4 GM",
                "gear_type": "camera",
                "rating": 0,
                "pick": 0,
                "burst_rep": 0,
                "burst_rating": 5,
                "burst_pick": 0,
            },
            {
                "date": "2026-05-03",
                "camera": "Unknown Camera",
                "lens": "",
                "gear_type": "camera",
                "rating": 0,
                "pick": 1,
                "burst_rep": 1,
                "burst_rating": 0,
                "burst_pick": 1,
            },
        ]
        snap = aggregate_gear_usage_snapshot(photos, scanned_roots=["D:/Photos/2026"], source_mode="scan")
        self.assertEqual(snap["source_mode"], "scan")
        self.assertEqual(snap["totals"]["raw"], {"shots": 3, "keepers": 2})
        self.assertEqual(snap["totals"]["folded"], {"shots": 2, "keepers": 2})
        self.assertIn("Sony A7M4", snap["cameras"])
        self.assertNotIn("Unknown Camera", snap["cameras"])
        self.assertIn("Sony FE 35mm f/1.4 GM", snap["lenses"])
        self.assertNotIn("", snap["lenses"])
        cam_stats = snap["cameras"]["Sony A7M4"]
        self.assertEqual(cam_stats["raw_shots"], 2)
        self.assertEqual(cam_stats["raw_keepers"], 1)
        self.assertEqual(cam_stats["folded_shots"], 1)
        self.assertEqual(cam_stats["folded_keepers"], 1)
        self.assertEqual(cam_stats["first_date"], "2026-05-01")
        self.assertEqual(cam_stats["last_date"], "2026-05-01")
        self.assertEqual(cam_stats["active_days"], 1)

    def test_bootstrap_from_cache_filters_roots_dedups_pairs_and_folds_bursts(self) -> None:
        from src.exif_scanner import build_snapshot_from_exif_cache

        normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root1 = tmp_path / "2026"
            root2 = tmp_path / "Archive"
            (root1 / "Trip").mkdir(parents=True)
            (root1 / "backups").mkdir(parents=True)
            (root2 / "Old").mkdir(parents=True)
            cache_file = tmp_path / "exif_cache.json"
            base_meta = {
                "mk": "SONY",
                "md": "ILCE-7M4",
                "lm": "FE 35mm F1.4 GM",
                "li": "",
                "ln": "",
                "ls": "",
                "fl": 35.0,
                "fl35": 35.0,
                "dt": "2026-06-01",
                "hr": 10,
                "sub": True,
                "dm": "burst",
                "bu": "",
            }
            entries = {
                str((root1 / "Trip" / "DSC0001.JPG")).lower(): {
                    "meta": {**base_meta, "ft": "JPEG", "ts": 100.0, "sq": 1, "rt": 5, "pk": 0}
                },
                str((root1 / "Trip" / "DSC0001.ARW")).lower(): {
                    "meta": {**base_meta, "ft": "ARW", "ts": 100.0, "sq": 1, "rt": 0, "pk": 0}
                },
                str((root1 / "Trip" / "DSC0001.xmp")).lower(): {
                    "meta": {**base_meta, "ft": "XMP", "ts": 100.0, "sq": 1, "rt": 0, "pk": 0}
                },
                str((root1 / "Trip" / "DSC0002.JPG")).lower(): {
                    "meta": {**base_meta, "ft": "JPEG", "ts": 100.2, "sq": 2, "rt": 0, "pk": 0}
                },
                str((root1 / "backups" / "SKIP01.JPG")).lower(): {
                    "meta": {**base_meta, "ft": "JPEG", "ts": 200.0, "sq": 1, "rt": 0, "pk": 0}
                },
                str((root2 / "Old" / "OUT01.JPG")).lower(): {
                    "meta": {**base_meta, "ft": "JPEG", "ts": 300.0, "sq": 1, "rt": 0, "pk": 0}
                },
            }
            cache_file.write_text(json.dumps({"entries": entries}), encoding="utf-8")

            snap = build_snapshot_from_exif_cache(cache_file, normalizer, photo_roots=[root1])
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertEqual(snap["source_mode"], "cache_fallback")
            self.assertEqual(snap["totals"]["raw"], {"shots": 2, "keepers": 1})
            self.assertEqual(snap["totals"]["folded"], {"shots": 1, "keepers": 1})
            self.assertIn("Sony α7 IV", snap["cameras"])
            self.assertEqual(snap["cameras"]["Sony α7 IV"]["raw_shots"], 2)
            self.assertEqual(snap["cameras"]["Sony α7 IV"]["folded_shots"], 1)

    def test_bootstrap_from_cache_supports_drive_root_paths(self) -> None:
        from src.exif_scanner import build_snapshot_from_exif_cache

        normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "exif_cache.json"
            drive_root = Path(Path.cwd().anchor or ("C:\\" if os.name == "nt" else "/"))
            sample_path = str(drive_root / "Photos2026" / "Trip" / "IMG_0001.JPG").lower()
            entries = {
                sample_path: {
                    "meta": {
                        "ft": "JPEG",
                        "mk": "SONY",
                        "md": "ILCE-7M4",
                        "lm": "FE 35mm F1.4 GM",
                        "li": "",
                        "ln": "",
                        "ls": "",
                        "fl": 35.0,
                        "fl35": 35.0,
                        "dt": "2026-07-01",
                        "hr": 12,
                        "ts": 100.0,
                        "sub": True,
                        "dm": "single",
                        "sq": 1,
                        "bu": "",
                        "rt": 5,
                        "pk": 0,
                    }
                }
            }
            cache_file.write_text(json.dumps({"entries": entries}), encoding="utf-8")
            snap = build_snapshot_from_exif_cache(cache_file, normalizer, photo_roots=[drive_root])
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertEqual(snap["totals"]["raw"]["shots"], 1)
            self.assertIn("Sony α7 IV", snap["cameras"])

    def test_cli_snapshot_guard_protects_existing_snapshot_on_adhoc_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            snap_path = tmp_path / "gear_usage_snapshot.json"
            r25 = tmp_path / "2025"
            r26 = tmp_path / "2026"
            trip = tmp_path / "Trip"
            for p in (r25, r26, trip):
                p.mkdir()

            # Missing snapshot -> should write even on ad-hoc folder
            self.assertTrue(
                lens_note.should_update_gear_snapshot([trip], [str(r25), str(r26)], snap_path, force_update=False)
            )
            snap_path.write_text("{}", encoding="utf-8")
            # Existing snapshot + ad-hoc root mismatch -> protect snapshot
            self.assertFalse(
                lens_note.should_update_gear_snapshot([trip], [str(r25), str(r26)], snap_path, force_update=False)
            )
            # Explicit force_update=True -> allow update
            self.assertTrue(
                lens_note.should_update_gear_snapshot([trip], [str(r25), str(r26)], snap_path, force_update=True)
            )
            # Matching config PhotoRoots -> allow update
            self.assertTrue(
                lens_note.should_update_gear_snapshot([r25, r26], [str(r25), str(r26)], snap_path, force_update=False)
            )


class TestGearLedgerEngine(unittest.TestCase):
    def test_sync_skips_unknown_honors_ignored_and_migrates_aliases(self) -> None:
        from datetime import date
        from src.gear_ledger import (
            load_gear_ledger,
            restore_ignored_exif_keys,
            save_gear_ledger,
            sync_snapshot_to_ledger,
        )

        normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        snapshot = {
            "totals": {"raw": {"shots": 100, "keepers": 20}, "folded": {"shots": 80, "keepers": 20}},
            "cameras": {
                "ILCE-7M4": {"gear_type": "camera", "raw_shots": 70, "raw_keepers": 15, "folded_shots": 60, "folded_keepers": 15},
                "Friend Cam": {"gear_type": "camera", "raw_shots": 20, "raw_keepers": 5, "folded_shots": 15, "folded_keepers": 5},
                "Unknown Camera": {"gear_type": "camera", "raw_shots": 10, "raw_keepers": 0, "folded_shots": 5, "folded_keepers": 0},
            },
            "lenses": {
                "FE 35mm": {"gear_type": "camera", "raw_shots": 70, "raw_keepers": 15, "folded_shots": 60, "folded_keepers": 15},
                "": {"gear_type": "camera", "raw_shots": 30, "raw_keepers": 5, "folded_shots": 20, "folded_keepers": 5},
            },
        }
        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": ["exif_camera:Friend Cam"],
            "items": [
                {
                    "id": "exif_camera:ILCE-7M4",
                    "name": "ILCE-7M4",
                    "source": "exif_camera",
                    "exif_key": "ILCE-7M4",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 12000.0,
                    "current_value": 9500.0,
                    "purchase_date": "2025-01-01",
                    "sold_date": "",
                    "allocation_mode": "exif",
                    "linked_exif_keys": [],
                    "custom_shots": 0,
                    "custom_keepers": 0,
                    "notes": "",
                }
            ],
        }

        updated, counts = sync_snapshot_to_ledger(ledger, snapshot, normalizer=normalizer)
        self.assertEqual(counts["migrated"], 1)
        self.assertEqual(counts["added"], 1)
        self.assertEqual(counts["skipped_ignored"], 1)
        ids = {it["id"]: it for it in updated["items"]}
        self.assertIn("exif_camera:Sony α7 IV", ids)
        self.assertNotIn("exif_camera:ILCE-7M4", ids)
        self.assertNotIn("exif_camera:Friend Cam", ids)
        self.assertNotIn("exif_camera:Unknown Camera", ids)
        self.assertNotIn("exif_lens:", ids)
        self.assertEqual(ids["exif_camera:Sony α7 IV"]["purchase_price"], 12000.0)
        self.assertEqual(ids["exif_camera:Sony α7 IV"]["current_value"], 9500.0)
        self.assertIn("exif_lens:FE 35mm", ids)

        restored = restore_ignored_exif_keys(updated)
        updated2, counts2 = sync_snapshot_to_ledger(restored, snapshot, normalizer=normalizer)
        self.assertEqual(counts2["added"], 1)
        self.assertTrue(any(it["id"] == "exif_camera:Friend Cam" for it in updated2["items"]))

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "gear_ledger.json"
            save_gear_ledger(p, updated2)
            loaded = load_gear_ledger(p)
            self.assertEqual(len(loaded["items"]), len(updated2["items"]))
            self.assertEqual(loaded["currency"], "¥")

    def test_alias_migration_preserves_both_when_target_already_exists(self) -> None:
        from src.gear_ledger import sync_snapshot_to_ledger

        normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": [],
            "items": [
                {
                    "id": "exif_camera:ILCE-7M4",
                    "name": "ILCE-7M4",
                    "source": "exif_camera",
                    "exif_key": "ILCE-7M4",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 11000.0,
                    "current_value": 9000.0,
                    "purchase_date": "",
                    "sold_date": "",
                    "allocation_mode": "exif",
                    "linked_exif_keys": [],
                    "custom_shots": 0,
                    "custom_keepers": 0,
                    "notes": "",
                },
                {
                    "id": "exif_camera:Sony α7 IV",
                    "name": "Sony α7 IV",
                    "source": "exif_camera",
                    "exif_key": "Sony α7 IV",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 12000.0,
                    "current_value": 9500.0,
                    "purchase_date": "",
                    "sold_date": "",
                    "allocation_mode": "exif",
                    "linked_exif_keys": [],
                    "custom_shots": 0,
                    "custom_keepers": 0,
                    "notes": "",
                },
            ],
        }
        updated, counts = sync_snapshot_to_ledger(ledger, {"cameras": {}, "lenses": {}}, normalizer=normalizer)
        self.assertEqual(counts["migrated"], 0)
        by_id = {it["id"]: it for it in updated["items"]}
        self.assertEqual(by_id["exif_camera:ILCE-7M4"]["purchase_price"], 11000.0)
        self.assertEqual(by_id["exif_camera:Sony α7 IV"]["purchase_price"], 12000.0)

    def test_evaluate_item_handles_owned_sold_appreciation_and_unvalued_item(self) -> None:
        from src.gear_ledger import evaluate_item_metrics

        snap = {
            "totals": {"folded": {"shots": 1000, "keepers": 250}, "raw": {"shots": 1000, "keepers": 250}},
            "cameras": {
                "CamA": {"folded_shots": 1000, "folded_keepers": 250, "raw_shots": 1000, "raw_keepers": 250},
                "ZeroCam": {"folded_shots": 0, "folded_keepers": 0, "raw_shots": 0, "raw_keepers": 0},
            },
            "lenses": {
                "LensB": {"folded_shots": 400, "folded_keepers": 100, "raw_shots": 400, "raw_keepers": 100},
                "LensC": {"folded_shots": 200, "folded_keepers": 50, "raw_shots": 200, "raw_keepers": 50},
            },
        }
        owned_m = evaluate_item_metrics(
            {
                "id": "exif_camera:CamA",
                "name": "CamA",
                "source": "exif_camera",
                "exif_key": "CamA",
                "category": "camera",
                "status": "owned",
                "purchase_price": 10000.0,
                "current_value": 8000.0,
                "allocation_mode": "exif",
            },
            snap,
        )
        self.assertAlmostEqual(owned_m["gross_cost_per_shot"], 10.0)
        self.assertAlmostEqual(owned_m["net_depreciation"], 2000.0)
        self.assertAlmostEqual(owned_m["retention_rate"], 0.8)
        self.assertAlmostEqual(owned_m["net_cost_per_shot"], 2.0)
        self.assertAlmostEqual(owned_m["net_cost_per_keeper"], 8.0)

        sold_app = evaluate_item_metrics(
            {
                "id": "exif_lens:LensB",
                "name": "LensB",
                "source": "exif_lens",
                "exif_key": "LensB",
                "category": "lens",
                "status": "sold",
                "purchase_price": 5000.0,
                "current_value": 5800.0,
                "allocation_mode": "exif",
            },
            snap,
        )
        self.assertAlmostEqual(sold_app["net_depreciation"], -800.0)
        self.assertAlmostEqual(sold_app["retention_rate"], 1.16)
        self.assertAlmostEqual(sold_app["net_cost_per_shot"], -2.0)
        self.assertAlmostEqual(sold_app["net_cost_per_keeper"], -8.0)

        unvalued = evaluate_item_metrics(
            {
                "id": "exif_lens:LensC",
                "name": "LensC",
                "source": "exif_lens",
                "exif_key": "LensC",
                "category": "lens",
                "status": "owned",
                "purchase_price": 6000.0,
                "current_value": None,
                "allocation_mode": "exif",
            },
            snap,
        )
        self.assertAlmostEqual(unvalued["gross_cost_per_shot"], 30.0)
        self.assertIsNone(unvalued["net_depreciation"])
        self.assertIsNone(unvalued["net_cost_per_shot"])
        self.assertIsNone(unvalued["retention_rate"])

        zero_shots = evaluate_item_metrics(
            {
                "id": "exif_camera:ZeroCam",
                "name": "ZeroCam",
                "source": "exif_camera",
                "exif_key": "ZeroCam",
                "category": "camera",
                "status": "owned",
                "purchase_price": 3000.0,
                "current_value": 2500.0,
                "allocation_mode": "exif",
            },
            snap,
        )
        self.assertIsNone(zero_shots["gross_cost_per_shot"])
        self.assertIsNone(zero_shots["net_cost_per_shot"])

    def test_holding_duration_short_hold_and_invalid_date_guards(self) -> None:
        from datetime import date
        from src.gear_ledger import evaluate_item_metrics

        as_of = date(2026, 6, 20)
        base = {
            "id": "manual:x",
            "name": "Lamp",
            "source": "manual",
            "category": "lighting",
            "status": "owned",
            "purchase_price": 3650.0,
            "current_value": 2920.0,
            "allocation_mode": "global",
        }
        short = evaluate_item_metrics({**base, "purchase_date": "2026-06-11"}, None, as_of_date=as_of)
        self.assertEqual(short["held_days"], 10)
        self.assertAlmostEqual(short["daily_cost"], 730.0 / 10.0)
        self.assertIsNone(short["annualized_depreciation_rate"])

        future = evaluate_item_metrics({**base, "purchase_date": "2026-06-25"}, None, as_of_date=as_of)
        self.assertEqual(future["held_days"], 1)

        year_hold = evaluate_item_metrics({**base, "purchase_date": "2025-06-21"}, None, as_of_date=as_of)
        self.assertEqual(year_hold["held_days"], 365)
        self.assertAlmostEqual(year_hold["annualized_depreciation_rate"], 730.0 / 3650.0)

        bad_date = evaluate_item_metrics({**base, "purchase_date": "2026-99-99"}, None, as_of_date=as_of)
        self.assertIsNone(bad_date["held_days"])
        self.assertIsNone(bad_date["daily_cost"])

        sold_hold = evaluate_item_metrics(
            {**base, "status": "sold", "purchase_date": "2026-01-01", "sold_date": "2026-01-31"},
            None,
            as_of_date=as_of,
        )
        self.assertEqual(sold_hold["held_days"], 31)

    def test_non_exif_allocation_modes_and_no_double_counting_portfolio(self) -> None:
        from datetime import date
        from src.gear_ledger import evaluate_ledger_portfolio

        as_of = date(2026, 1, 10)
        snapshot = {
            "totals": {"folded": {"shots": 1000, "keepers": 200}, "raw": {"shots": 1500, "keepers": 220}},
            "cameras": {"Body": {"folded_shots": 1000, "folded_keepers": 200, "raw_shots": 1500, "raw_keepers": 220}},
            "lenses": {"Lens": {"folded_shots": 500, "folded_keepers": 100, "raw_shots": 700, "raw_keepers": 110}},
        }
        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": [],
            "items": [
                {
                    "id": "exif_camera:Body",
                    "name": "Body",
                    "source": "exif_camera",
                    "exif_key": "Body",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 10000.0,
                    "current_value": 8000.0,
                    "purchase_date": "2026-01-01",
                    "allocation_mode": "exif",
                },
                {
                    "id": "exif_lens:Lens",
                    "name": "Lens",
                    "source": "exif_lens",
                    "exif_key": "Lens",
                    "category": "lens",
                    "status": "owned",
                    "purchase_price": 5000.0,
                    "current_value": 4500.0,
                    "purchase_date": "2026-01-01",
                    "allocation_mode": "exif",
                },
                {
                    "id": "manual:light1",
                    "name": "AD300Pro",
                    "source": "manual",
                    "exif_key": "",
                    "category": "lighting",
                    "status": "owned",
                    "purchase_price": 2000.0,
                    "current_value": 1500.0,
                    "purchase_date": "2026-01-01",
                    "allocation_mode": "global",
                },
                {
                    "id": "manual:mod1",
                    "name": "Softbox",
                    "source": "manual",
                    "exif_key": "",
                    "category": "modifier",
                    "status": "owned",
                    "purchase_price": 500.0,
                    "current_value": 300.0,
                    "purchase_date": "2026-01-01",
                    "allocation_mode": "linked_exif",
                    "linked_exif_keys": ["lens:Lens"],
                },
                {
                    "id": "manual:tripod1",
                    "name": "Carbon Tripod",
                    "source": "manual",
                    "exif_key": "",
                    "category": "support",
                    "status": "owned",
                    "purchase_price": 300.0,
                    "current_value": None,
                    "purchase_date": "2026-01-01",
                    "allocation_mode": "custom_shots",
                    "custom_shots": 100,
                    "custom_keepers": 0,
                },
            ],
        }

        res = evaluate_ledger_portfolio(ledger, snapshot, mode="folded", as_of_date=as_of)
        s = res["summary"]
        self.assertAlmostEqual(s["owned_purchase_sum"], 17800.0)
        self.assertAlmostEqual(s["owned_current_sum"], 14300.0)
        self.assertAlmostEqual(s["paired_purchase_sum"], 17500.0)
        self.assertAlmostEqual(s["paired_net_dep"], 3200.0)
        self.assertEqual(s["missing_valuation_count"], 1)
        self.assertAlmostEqual(s["overall_retention_rate"], 14300.0 / 17500.0)
        self.assertAlmostEqual(s["gross_cost_per_shot"], 17.8)
        self.assertAlmostEqual(s["net_cost_per_shot"], 3.2)
        self.assertAlmostEqual(s["net_cost_per_keeper"], 16.0)
        # Body(200) + Lens(50) + Light(50) + Softbox(20) = 320/day (Tripod has None current_value)
        self.assertAlmostEqual(s["portfolio_daily_cost"], 320.0)

        items_by_id = {it["id"]: it for it in res["items"]}
        self.assertEqual(items_by_id["manual:mod1"]["shots"], 500)
        self.assertAlmostEqual(items_by_id["manual:mod1"]["net_cost_per_shot"], 0.4)
        self.assertEqual(items_by_id["manual:tripod1"]["shots"], 100)
        self.assertAlmostEqual(items_by_id["manual:tripod1"]["gross_cost_per_shot"], 3.0)
        self.assertIsNone(items_by_id["manual:tripod1"]["gross_cost_per_keeper"])

        lens_only = evaluate_ledger_portfolio(ledger, snapshot, mode="folded", category_filter="lens", as_of_date=as_of)
        self.assertAlmostEqual(lens_only["summary"]["gross_cost_per_shot"], 5.0)

    def test_sync_snapshot_alias_migration_resolves_shots_without_rescan(self) -> None:
        from src.gear_ledger import evaluate_ledger_portfolio, normalize_snapshot_aliases, sync_snapshot_to_ledger

        normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        stale_snapshot = {
            "totals": {"folded": {"shots": 500, "keepers": 120}, "raw": {"shots": 600, "keepers": 130}},
            "cameras": {
                "ILCE-7M4": {
                    "gear_type": "camera",
                    "raw_shots": 600,
                    "raw_keepers": 130,
                    "folded_shots": 500,
                    "folded_keepers": 120,
                    "first_date": "2026-01-01",
                    "last_date": "2026-06-01",
                    "active_days": 5,
                }
            },
            "lenses": {},
        }
        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": [],
            "items": [
                {
                    "id": "exif_camera:ILCE-7M4",
                    "name": "ILCE-7M4",
                    "source": "exif_camera",
                    "exif_key": "ILCE-7M4",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 10000.0,
                    "current_value": 8000.0,
                }
            ],
        }
        updated, counts = sync_snapshot_to_ledger(ledger, stale_snapshot, normalizer=normalizer)
        self.assertEqual(counts["migrated"], 1)
        norm_snap = normalize_snapshot_aliases(stale_snapshot, normalizer)
        ev = evaluate_ledger_portfolio(updated, norm_snap, mode="folded")
        cam_row = ev["items"][0]
        self.assertEqual(cam_row["shots"], 500)
        self.assertEqual(cam_row["keepers"], 120)
        self.assertAlmostEqual(cam_row["net_cost_per_shot"], 4.0)

    def test_realized_loss_excludes_unvalued_sold_items_and_clean_guards_infinity(self) -> None:
        from src.gear_ledger import _clean_nonneg_int, _clean_price, evaluate_ledger_portfolio

        self.assertIsNone(_clean_price("inf"))
        self.assertIsNone(_clean_price("-100"))
        self.assertIsNone(_clean_price("nan"))
        self.assertEqual(_clean_nonneg_int("inf"), 0)
        self.assertEqual(_clean_nonneg_int("-5"), 0)

        ledger_unvalued_only = {
            "version": 1,
            "currency": "¥",
            "items": [
                {
                    "id": "manual:sold1",
                    "name": "Sold Unvalued",
                    "source": "manual",
                    "category": "lens",
                    "status": "sold",
                    "purchase_price": 3000.0,
                    "current_value": None,
                }
            ],
        }
        ev1 = evaluate_ledger_portfolio(ledger_unvalued_only, None)
        self.assertIsNone(ev1["summary"]["realized_loss"])

        ledger_mixed = {
            "version": 1,
            "currency": "¥",
            "items": [
                *ledger_unvalued_only["items"],
                {
                    "id": "manual:sold2",
                    "name": "Sold Valued",
                    "source": "manual",
                    "category": "lens",
                    "status": "sold",
                    "purchase_price": 5000.0,
                    "current_value": 4000.0,
                },
            ],
        }
        ev2 = evaluate_ledger_portfolio(ledger_mixed, None)
        self.assertAlmostEqual(ev2["summary"]["realized_loss"], 1000.0)


class TestGearReportHtml(unittest.TestCase):
    def test_build_gear_report_html_embeds_escaped_payload_and_renders_sections(self) -> None:
        from datetime import date
        from src.app_paths import get_gear_template_path
        from src.gear_ledger import build_gear_report_html

        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": [],
            "items": [
                {
                    "id": "exif_camera:Sony α7 IV",
                    "name": "Sony α7 IV",
                    "source": "exif_camera",
                    "exif_key": "Sony α7 IV",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 14500.0,
                    "current_value": 10800.0,
                    "purchase_date": "2024-03-01",
                    "allocation_mode": "exif",
                },
                {
                    "id": "manual:xss1",
                    "name": "Godox </script><script>alert(1)</script>",
                    "source": "manual",
                    "exif_key": "",
                    "category": "lighting",
                    "status": "owned",
                    "purchase_price": 2400.0,
                    "current_value": 1700.0,
                    "purchase_date": "2025-01-15",
                    "allocation_mode": "global",
                },
            ],
        }
        snapshot = {
            "scanned_at": "2026-12-12 20:00:00",
            "roots": ["D:/Photos/2026"],
            "source_mode": "scan",
            "totals": {"folded": {"shots": 800, "keepers": 160}, "raw": {"shots": 1000, "keepers": 180}},
            "cameras": {"Sony α7 IV": {"folded_shots": 800, "folded_keepers": 160, "raw_shots": 1000, "raw_keepers": 180}},
            "lenses": {},
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "lens-note-gear-ledger.html"
            built = build_gear_report_html(
                ledger=ledger,
                snapshot=snapshot,
                template_path=get_gear_template_path(PROJECT_ROOT),
                output_path=out_path,
                default_lang="zh",
                mode="folded",
                as_of_date=date(2026, 12, 12),
            )
            self.assertEqual(built, out_path)
            self.assertTrue(out_path.is_file())
            html = out_path.read_text(encoding="utf-8")
            self.assertIn("/*__GEAR_LEDGER_DATA__*/", html)
            self.assertNotIn("Godox </script>", html)
            self.assertIn("Godox \\u003c/script>", html)
            self.assertIn("14500.0", html)
            self.assertIn("categoryChart", html)
            self.assertIn("quadChart", html)
            self.assertIn("ledgerTableWrap", html)

    def test_main_report_remains_completely_isolated_from_gear_ledger_prices(self) -> None:
        from src.report_builder import build_html_report

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ledger_file = tmp_path / "gear_ledger.json"
            ledger_file.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "currency": "¥",
                        "items": [
                            {
                                "id": "exif_camera:Sony α7 IV",
                                "name": "Sony α7 IV",
                                "source": "exif_camera",
                                "exif_key": "Sony α7 IV",
                                "category": "camera",
                                "status": "owned",
                                "purchase_price": 98765.43,
                                "current_value": 54321.1,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dataset = {
                "photos": [
                    {
                        "date": "2026-06-01",
                        "hour": 17,
                        "outing": "StreetWalk",
                        "root": "2026",
                        "camera": "Sony α7 IV",
                        "lens": "Sony FE 35mm f/1.4 GM",
                        "gear_type": "camera",
                        "fl35": 35.0,
                        "fl_phys": 35.0,
                        "rating": 5,
                        "pick": 0,
                        "orient": "L",
                        "burst_rep": 1,
                        "burst_rating": 5,
                        "burst_pick": 0,
                        "fnum": 1.4,
                        "iso": 100,
                    }
                ],
                "health": {"logical_photos": 1},
            }
            main_out = tmp_path / "2026_lens-note.html"
            build_html_report(dataset, get_template_path(PROJECT_ROOT), main_out, default_lang="zh")
            main_html = main_out.read_text(encoding="utf-8")
            self.assertNotIn("98765", main_html)
            self.assertNotIn("54321", main_html)
            self.assertNotIn("purchase_price", main_html)

    def test_gear_report_html_safe_localstorage_and_escaped_currency(self) -> None:
        from src.app_paths import get_gear_template_path
        from src.gear_ledger import build_gear_report_html

        tpl_text = get_gear_template_path(PROJECT_ROOT).read_text(encoding="utf-8")
        self.assertIn('try { pref = localStorage.getItem("ln_gear_theme")', tpl_text)
        self.assertIn('/*__GEAR_RUNTIME__*/{"mode":"report"}', tpl_text)
        self.assertNotIn(".innerHTML", tpl_text)

        ledger = {
            "version": 1,
            "currency": "<img/src=x>",
            "items": [
                {
                    "id": "manual:l1",
                    "name": "Light",
                    "source": "manual",
                    "category": "lighting",
                    "status": "owned",
                    "purchase_price": 1000.0,
                    "current_value": 800.0,
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "gear.html"
            build_gear_report_html(ledger, None, get_gear_template_path(PROJECT_ROOT), out_path)
            html = out_path.read_text(encoding="utf-8")
            self.assertNotIn("<img/src=x>", html)
            self.assertIn("\\u003cimg/src=x>", html)


class TestGuiLedgerPanel(unittest.TestCase):
    def test_gear_ledger_launcher_sync_export_and_server_toggle(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets
        from src.app_paths import get_gear_ledger_path, get_gear_snapshot_path
        from src.gear_ledger import load_gear_ledger, save_gear_snapshot
        from src.gui_ledger_panel import GearLedgerPage
        from src.gui_qt import resolve_theme_palette

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        opened_paths: list[Path] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "templates").mkdir()
            shutil.copy2(PROJECT_ROOT / "templates" / "gear_report_template.html", root / "templates" / "gear_report_template.html")
            shutil.copy2(PROJECT_ROOT / "gear_aliases.json", root / "gear_aliases.json")

            snapshot = {
                "version": 1,
                "scanned_at": "2026-12-12 20:00:00",
                "roots": [str(root / "2026")],
                "source_mode": "scan",
                "totals": {"folded": {"shots": 400, "keepers": 80}, "raw": {"shots": 500, "keepers": 90}},
                "cameras": {"Sony α7 IV": {"gear_type": "camera", "raw_shots": 500, "raw_keepers": 90, "folded_shots": 400, "folded_keepers": 80}},
                "lenses": {"Sony FE 35mm f/1.4 GM": {"gear_type": "camera", "raw_shots": 300, "raw_keepers": 60, "folded_shots": 250, "folded_keepers": 55}},
            }
            save_gear_snapshot(get_gear_snapshot_path(root), snapshot)

            page = GearLedgerPage(
                project_root=root,
                open_browser_fn=lambda p: opened_paths.append(p),
                lang="zh",
            )
            page.apply_theme(resolve_theme_palette("amber_dark"))
            page._on_sync_clicked()
            persisted = load_gear_ledger(get_gear_ledger_path(root))
            self.assertEqual(len(persisted["items"]), 2)
            self.assertEqual(page._kpi_cards[0][2].text(), "2")

            with mock.patch("src.gui_ledger_panel.webbrowser.open") as m_open:
                page._on_open_web_workbench()
                self.assertTrue(page._server.is_running)
                m_open.assert_called_once()
                page._on_stop_web_workbench()
                self.assertFalse(page._server.is_running)

            page._on_generate_html()
            self.assertTrue(page._last_html is not None and page._last_html.is_file())
            self.assertEqual(opened_paths, [page._last_html])
            page.shutdown_server()
            page.close()
            app.processEvents()

    def test_main_window_on_scan_done_autosyncs_new_gear_into_nonempty_ledger(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from src.app_paths import get_gear_ledger_path, get_gear_snapshot_path
        from src.gear_ledger import load_gear_ledger, save_gear_ledger, save_gear_snapshot
        from src.gui_qt import LensNoteMainWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "gear_aliases.json").write_text((PROJECT_ROOT / "gear_aliases.json").read_text(encoding="utf-8"), encoding="utf-8")
            save_gear_ledger(
                get_gear_ledger_path(td),
                {
                    "version": 1,
                    "currency": "¥",
                    "ignored_exif_keys": ["exif_camera:IgnoredCam"],
                    "items": [
                        {
                            "id": "manual:light1",
                            "name": "Existing Light",
                            "source": "manual",
                            "category": "lighting",
                            "status": "owned",
                            "purchase_price": 1000.0,
                            "current_value": 800.0,
                        }
                    ],
                },
            )
            win = LensNoteMainWindow(
                initial_roots=[],
                project_root=td,
                config_loader=lambda: {"PhotoRoots": [], "ExcludeFolders": [], "Lang": "zh"},
                config_saver=lambda *_: None,
                open_browser_fn=lambda *_: None,
            )
            save_gear_snapshot(
                get_gear_snapshot_path(td),
                {
                    "version": 1,
                    "scanned_at": "2026-12-12 22:00:00",
                    "roots": [str(td)],
                    "source_mode": "scan",
                    "totals": {"folded": {"shots": 50, "keepers": 10}, "raw": {"shots": 60, "keepers": 10}},
                    "cameras": {"IgnoredCam": {"gear_type": "camera", "raw_shots": 10, "raw_keepers": 0, "folded_shots": 10, "folded_keepers": 0}},
                    "lenses": {"Sony FE 85mm f/1.4 GM": {"gear_type": "camera", "raw_shots": 50, "raw_keepers": 10, "folded_shots": 40, "folded_keepers": 10}},
                },
            )
            out_rep = td / "output" / "r.html"
            out_rep.parent.mkdir(parents=True, exist_ok=True)
            out_rep.write_text("<html/>", encoding="utf-8")
            win._on_scan_done({"logical_photos": 50, "deduped_pairs": 0, "rated_photos": 10, "elapsed_sec": 0.1}, str(out_rep))
            app.processEvents()

            saved = load_gear_ledger(get_gear_ledger_path(td))
            ids = {it["id"] for it in saved["items"]}
            self.assertIn("manual:light1", ids)
            self.assertIn("exif_lens:Sony FE 85mm f/1.4 GM", ids)
            self.assertNotIn("exif_camera:IgnoredCam", ids)
            win.close()
            app.processEvents()

    def test_gear_ledger_page_responsive_across_sizes_and_scaled_fonts(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets
        from src.app_paths import get_gear_ledger_path, get_gear_snapshot_path
        from src.gear_ledger import save_gear_ledger, save_gear_snapshot
        from src.gui_ledger_panel import GearLedgerPage
        from src.gui_qt import build_theme_qss, resolve_theme_palette

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(PROJECT_ROOT / "gear_aliases.json", root / "gear_aliases.json")
            save_gear_snapshot(
                get_gear_snapshot_path(root),
                {
                    "version": 1,
                    "scanned_at": "2026-12-14 09:00:00",
                    "roots": [str(root)],
                    "source_mode": "scan",
                    "totals": {"folded": {"shots": 12000, "keepers": 1800}, "raw": {"shots": 15000, "keepers": 1900}},
                    "cameras": {
                        "Sony α7R V": {"gear_type": "camera", "raw_shots": 9000, "raw_keepers": 1200, "folded_shots": 7000, "folded_keepers": 1100},
                    },
                    "lenses": {
                        "Sony FE 70-200mm f/2.8 GM OSS II": {"gear_type": "camera", "raw_shots": 6000, "raw_keepers": 800, "folded_shots": 5000, "folded_keepers": 750},
                    },
                },
            )
            save_gear_ledger(
                get_gear_ledger_path(root),
                {
                    "version": 1,
                    "currency": "¥",
                    "ignored_exif_keys": [],
                    "items": [
                        {
                            "id": "exif_camera:Sony α7R V",
                            "name": "Sony α7R V",
                            "source": "exif_camera",
                            "exif_key": "Sony α7R V",
                            "category": "camera",
                            "status": "owned",
                            "purchase_price": 23500.0,
                            "current_value": 18200.0,
                            "purchase_date": "2024-06-01",
                        },
                        {
                            "id": "exif_lens:Sony FE 70-200mm f/2.8 GM OSS II",
                            "name": "Sony FE 70-200mm f/2.8 GM OSS II",
                            "source": "exif_lens",
                            "exif_key": "Sony FE 70-200mm f/2.8 GM OSS II",
                            "category": "lens",
                            "status": "owned",
                            "purchase_price": 18999.0,
                            "current_value": 16200.0,
                            "purchase_date": "2025-01-10",
                        },
                        {
                            "id": "manual:light1",
                            "name": "Aputure Amaran 200x S",
                            "source": "manual",
                            "category": "lighting",
                            "status": "owned",
                            "purchase_price": 2200.0,
                            "current_value": 1650.0,
                            "purchase_date": "2025-03-15",
                            "allocation_mode": "global",
                        },
                    ],
                },
            )

            pal = resolve_theme_palette("bw_light")
            page = GearLedgerPage(project_root=root, open_browser_fn=lambda *_: None, lang="zh")
            page.setStyleSheet(build_theme_qss(pal))
            page.apply_theme(pal)

            # 1. Compact width (680x580) -> 2x2 KPI grid
            page.resize(680, 580)
            page.show()
            app.processEvents()
            self.assertEqual(page._kpi_cols, 2)

            # 2. Default & Wide sizes (920x700 & 1320x820) + EN/ZH toggle -> 1x4 KPI grid, non-overlapping CTAs
            for lang_code in ("zh", "en"):
                page.set_lang(lang_code)
                for w, h in ((920, 700), (1320, 820)):
                    page.resize(w, h)
                    app.processEvents()
                    app.processEvents()
                    self.assertEqual(page._kpi_cols, 4)
                    btns = [page.open_web_btn, page.stop_web_btn, page.sync_btn, page.gen_html_btn, page.open_html_btn]
                    for b in btns:
                        self.assertGreaterEqual(b.width(), 40)
                        self.assertGreaterEqual(b.height(), 20)

            page.shutdown_server()
            page.close()
            app.processEvents()


class TestGearWebServer(unittest.TestCase):
    def test_workbench_server_auth_crud_b3_restore_b5_stale_and_export(self) -> None:
        import urllib.error
        import urllib.request
        from src.app_paths import get_gear_ledger_path, get_gear_snapshot_path
        from src.gear_web_server import GearWebServer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "templates").mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECT_ROOT / "templates" / "gear_report_template.html", root / "templates" / "gear_report_template.html")
            shutil.copy2(PROJECT_ROOT / "gear_aliases.json", root / "gear_aliases.json")
            get_gear_snapshot_path(root).write_text(
                json.dumps(
                    {
                        "scanned_at": "2026-12-14 10:00:00",
                        "source_mode": "exif_cache",
                        "totals": {"folded": {"shots": 500, "keepers": 80}, "raw": {"shots": 600, "keepers": 90}},
                        "cameras": {"Sony α7 IV": {"folded_shots": 500, "folded_keepers": 80, "raw_shots": 600, "raw_keepers": 90}},
                        "lenses": {},
                    }
                ),
                encoding="utf-8",
            )

            srv = GearWebServer(project_root=root, default_lang="zh")
            url = srv.start()
            try:
                base = srv.base_url
                tok = srv.token
                self.assertIn("127.0.0.1:", base)
                self.assertTrue(url.startswith(base))

                # 1. Missing token -> 403
                with self.assertRaises(urllib.error.HTTPError) as ctx_403:
                    urllib.request.urlopen(f"{base}/api/state", timeout=5)
                self.assertEqual(ctx_403.exception.code, 403)

                # 2. Bad Origin on POST -> 403
                bad_req = urllib.request.Request(
                    f"{base}/api/ledger/sync",
                    data=b"{}",
                    method="POST",
                    headers={"X-LensNote-Token": tok, "Origin": "https://evil.example", "Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_orig:
                    urllib.request.urlopen(bad_req, timeout=5)
                self.assertEqual(ctx_orig.exception.code, 403)

                def _api(path: str, method: str = "GET", payload: Optional[dict] = None) -> tuple[int, dict]:
                    hdrs = {"X-LensNote-Token": tok}
                    raw = None
                    if payload is not None:
                        raw = json.dumps(payload).encode("utf-8")
                        hdrs["Content-Type"] = "application/json"
                    req = urllib.request.Request(f"{base}{path}", data=raw, method=method, headers=hdrs)
                    try:
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return resp.status, json.loads(resp.read().decode("utf-8"))
                    except urllib.error.HTTPError as e:
                        return e.code, json.loads(e.read().decode("utf-8"))

                # 3. Sync EXIF camera
                code, st = _api("/api/ledger/sync", "POST", {})
                self.assertEqual(code, 200)
                self.assertEqual(st["sync_counts"]["added"], 1)
                ts1 = st["server"]["ledger_updated_at"]

                # 4. Update price & YYYYMMDD date -> normalized to YYYY/MM/DD
                code, st = _api(
                    "/api/ledger/item",
                    "POST",
                    {
                        "id": "exif_camera:Sony α7 IV",
                        "purchase_price": 15000,
                        "current_value": 12000,
                        "purchase_date": "20250315",
                        "notes": "main body",
                        "base_updated_at": ts1,
                    },
                )
                self.assertEqual(code, 200)
                self.assertEqual(st["report"]["items"][0]["purchase_price"], 15000.0)
                self.assertEqual(st["report"]["items"][0]["purchase_date"], "2025/03/15")
                self.assertEqual(st["report"]["items"][0]["allocation_mode"], "exif")

                # 5. Stale base_updated_at check -> 409 (B5)
                code_stale, st_stale = _api(
                    "/api/ledger/item",
                    "POST",
                    {"id": "exif_camera:Sony α7 IV", "purchase_price": 14000, "base_updated_at": "1999-01-01 00:00:00"},
                )
                self.assertEqual(code_stale, 409)
                self.assertEqual(st_stale["error"], "stale")

                # 6. Soft-ignore then restore preserves price & notes (B3)
                code, st = _api("/api/ledger/delete", "POST", {"id": "exif_camera:Sony α7 IV"})
                self.assertEqual(code, 200)
                self.assertEqual(len(st["report"]["items"]), 0)
                self.assertIn("exif_camera:Sony α7 IV", st["ledger"]["ignored_exif_keys"])

                code, st = _api("/api/ledger/restore-ignored", "POST", {"keys": ["exif_camera:Sony α7 IV"]})
                self.assertEqual(code, 200)
                self.assertEqual(len(st["report"]["items"]), 1)
                restored_item = st["report"]["items"][0]
                self.assertEqual(restored_item["purchase_price"], 15000.0)
                self.assertEqual(restored_item["current_value"], 12000.0)
                self.assertEqual(restored_item["notes"], "main body")

                # 7. Export standalone offline HTML report
                code, exp = _api("/api/export-html", "POST", {"default_lang": "zh", "mode": "folded"})
                self.assertEqual(code, 200)
                out_html = Path(exp["output_path"])
                self.assertTrue(out_html.is_file())
                html_txt = out_html.read_text(encoding="utf-8")
                self.assertIn("/*__GEAR_LEDGER_DATA__*/", html_txt)
                self.assertIn('"mode":"report"', html_txt)
                self.assertTrue(get_gear_ledger_path(root).is_file())
            finally:
                srv.stop()


class TestComprehensiveAuditFixes(unittest.TestCase):
    def test_archive_extraction_and_download_url_security(self) -> None:
        import io
        import tarfile
        import zipfile
        from src.exiftool_setup import _is_allowed_download_url, _safe_extract_tar, _safe_extract_zip

        self.assertTrue(_is_allowed_download_url("https://exiftool.org/Image-ExifTool-13.00.tar.gz"))
        self.assertTrue(_is_allowed_download_url("https://downloads.sourceforge.net/project/exiftool/foo.zip"))
        self.assertFalse(_is_allowed_download_url("http://exiftool.org/insecure.tar.gz"))
        self.assertFalse(_is_allowed_download_url("https://evil.example.com/exiftool.zip"))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out"
            dest.mkdir()
            # Reject tar symlink escape
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                info = tarfile.TarInfo("evil_link")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            buf.seek(0)
            with tarfile.open(fileobj=buf, mode="r") as tf:
                with self.assertRaises(RuntimeError):
                    _safe_extract_tar(tf, dest)

            # Reject zip traversal
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            zbuf.seek(0)
            with zipfile.ZipFile(zbuf, "r") as zf:
                with self.assertRaises(RuntimeError):
                    _safe_extract_zip(zf, dest)

    def test_scanner_heic_invalid_dates_and_cache_fallback_without_normalizer(self) -> None:
        from src.exif_scanner import (
            RENDERED_EXTS,
            _parse_exif_datetime,
            build_snapshot_from_exif_cache,
        )

        self.assertIn(".heic", RENDERED_EXTS)
        self.assertEqual(_parse_exif_datetime("0000:00:00 00:00:00")[0], None)
        self.assertEqual(_parse_exif_datetime("2026:02:30 12:00:00")[0], None)
        ds, hr, ep, _ = _parse_exif_datetime("2026:06:15 09:30:00")
        self.assertEqual((ds, hr), ("2026-06-15", 9))
        self.assertIsNotNone(ep)

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "exif_cache.json"
            sample = str(Path(tmp) / "backup" / "DSC0001.JPG").lower()
            cache_file.write_text(
                json.dumps(
                    {
                        "entries": {
                            sample: {
                                "meta": {
                                    "ft": "JPEG",
                                    "mk": "SONY",
                                    "md": "ILCE-7M4",
                                    "lm": "FE 35mm F1.4 GM",
                                    "dt": "2026-06-01",
                                    "hr": 10,
                                    "ts": 100.0,
                                    "rt": 4,
                                    "pk": 0,
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            snap = build_snapshot_from_exif_cache(cache_file, normalizer=None)
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertEqual(snap["totals"]["raw"]["shots"], 1)

    def test_normalizer_gfx_action_and_nikon_lens_fixes(self) -> None:
        norm = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        _, gtype_gfx, crop_gfx = norm.normalize_camera("FUJIFILM", "GFX 100S")
        self.assertEqual(gtype_gfx, "camera")
        self.assertAlmostEqual(crop_gfx, 0.79)

        _, gtype_kiss, _ = norm.normalize_camera("Canon", "Canon EOS Kiss X3")
        self.assertEqual(gtype_kiss, "camera")

        lens = norm.normalize_lens("24.0 mm f/1.7", "", "", "", gear_type="camera", camera_name="Nikon Z 50")
        self.assertNotIn("DJI", lens)

    def test_ledger_dates_booleans_strict_load_and_alias_ignored_links(self) -> None:
        from datetime import date
        from src.gear_ledger import (
            _clean_nonneg_int,
            _clean_price,
            _parse_iso_date,
            build_gear_payload,
            evaluate_item_metrics,
            load_gear_ledger,
            sync_snapshot_to_ledger,
        )

        self.assertIsNone(_clean_price(True))
        self.assertIsNone(_clean_price(False))
        self.assertEqual(_clean_nonneg_int(True), 0)
        self.assertIsNone(_parse_iso_date("202611"))
        self.assertIsNone(_parse_iso_date("2026125"))
        self.assertEqual(_parse_iso_date("20261102"), date(2026, 11, 2))

        sold_inv = evaluate_item_metrics(
            {
                "id": "manual:s1",
                "name": "Lens",
                "source": "manual",
                "category": "lens",
                "status": "sold",
                "purchase_price": 5000,
                "current_value": 4000,
                "purchase_date": "2026/06/01",
                "sold_date": "2026/01/01",
            },
            None,
            as_of_date=date(2026, 12, 1),
        )
        self.assertIsNone(sold_inv["held_days"])
        self.assertFalse(sold_inv["date_valid"])

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "gear_ledger.json"
            bad.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(Exception):
                load_gear_ledger(bad, strict=True)

        norm = GearNormalizer(get_aliases_path(PROJECT_ROOT))
        ledger = {
            "version": 1,
            "currency": "¥",
            "ignored_exif_keys": ["exif_camera:ILCE-7M4"],
            "items": [
                {
                    "id": "exif_camera:ILCE-7M4",
                    "name": "ILCE-7M4",
                    "source": "exif_camera",
                    "exif_key": "ILCE-7M4",
                    "category": "camera",
                    "status": "owned",
                    "purchase_price": 12000,
                    "ignored": True,
                },
                {
                    "id": "manual:flash",
                    "name": "AD200",
                    "source": "manual",
                    "category": "lighting",
                    "status": "owned",
                    "allocation_mode": "linked_exif",
                    "linked_exif_keys": ["camera:ILCE-7M4"],
                },
            ],
        }
        snap = {"cameras": {"Sony α7 IV": {"folded_shots": 100, "folded_keepers": 20}}, "lenses": {}}
        synced, _ = sync_snapshot_to_ledger(ledger, snap, normalizer=norm)
        self.assertIn("exif_camera:Sony α7 IV", synced["ignored_exif_keys"])
        flash = next(x for x in synced["items"] if x["id"] == "manual:flash")
        self.assertEqual(flash["linked_exif_keys"], ["camera:Sony α7 IV"])
        payload = build_gear_payload(synced, snap, normalizer=norm)
        self.assertNotIn("Sony α7 IV", payload["available_exif_links"]["cameras"])

    def test_web_server_security_headers_and_validation(self) -> None:
        import urllib.error
        import urllib.request
        from src.gear_web_server import GearWebServer

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "templates").mkdir()
            shutil.copy(PROJECT_ROOT / "templates" / "gear_report_template.html", td / "templates" / "gear_report_template.html")
            srv = GearWebServer(project_root=td, default_lang="zh")
            url = srv.start()
            try:
                with urllib.request.urlopen(url, timeout=5) as resp:
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                    self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
                    self.assertIn("default-src 'none'", resp.headers.get("Content-Security-Policy") or "")

                with urllib.request.urlopen(f"{srv.base_url}/favicon.ico", timeout=5) as fav:
                    self.assertEqual(fav.status, 204)

                # /api/ping must reject query token
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{srv.base_url}/api/ping?token={srv.token}", timeout=5)
                self.assertEqual(ctx.exception.code, 403)

                def _post(path: str, payload: dict) -> tuple[int, dict]:
                    req = urllib.request.Request(
                        f"{srv.base_url}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-LensNote-Token": srv.token},
                        method="POST",
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=5) as r:
                            return r.status, json.loads(r.read().decode("utf-8"))
                    except urllib.error.HTTPError as e:
                        return e.code, json.loads(e.read().decode("utf-8"))

                self.assertEqual(_post("/api/ledger/item", {"name": "X", "purchase_price": True})[0], 400)
                self.assertEqual(
                    _post(
                        "/api/ledger/item",
                        {"name": "X", "status": "sold", "purchase_date": "2026/06/01", "sold_date": "2026/01/01"},
                    )[0],
                    400,
                )
                self.assertEqual(
                    _post(
                        "/api/ledger/item",
                        {"name": "X", "allocation_mode": "custom_shots", "custom_shots": 10, "custom_keepers": 50},
                    )[0],
                    400,
                )
                self.assertEqual(_post("/api/ledger/item", {"id": "exif_camera:Fake", "name": "Fake"})[0], 400)
                self.assertEqual(_post("/api/ledger/restore-ignored", {"keys": "exif_camera:A"})[0], 400)
                self.assertEqual(
                    _post("/api/import-json", {"ledger": {"items": [], "ignored_exif_keys": "bad"}})[0],
                    400,
                )
            finally:
                srv.stop()

    def test_report_builder_backfills_rated_photos_and_escapes_tokens(self) -> None:
        from src.report_builder import build_html_report, build_report_payload

        ds = {
            "photos": [
                {
                    "date": "2026-06-01",
                    "hour": 10,
                    "outing": "Trip __DEFAULT_LANG__ <!--x-->",
                    "camera": "CamA",
                    "lens": "LensA",
                    "gear_type": "camera",
                    "rating": 4,
                    "pick": 1,
                    "burst_rep": 1,
                    "burst_rating": 4,
                    "burst_pick": 1,
                }
            ],
            "health": {},
        }
        payload = build_report_payload(ds)
        self.assertEqual(payload["health"]["rated_photos"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.html"
            build_html_report(ds, PROJECT_ROOT / "templates" / "report_template.html", out, default_lang="en")
            txt = out.read_text(encoding="utf-8")
            self.assertIn("__DEFAULT_LANG__", txt)
            self.assertIn("\\u003c!--x-->", txt)

    def test_i18n_mnemonic_and_normalization(self) -> None:
        from src.i18n import t

        self.assertIn("&&", t("en", "gui_btn_run"))
        self.assertEqual(t("EN-US", "gui_btn_run"), "Generate && Open Report")
        self.assertIn("扫描与生成", t("zh", "gui_workbench_snapshot_none"))


if __name__ == "__main__":
    unittest.main()
