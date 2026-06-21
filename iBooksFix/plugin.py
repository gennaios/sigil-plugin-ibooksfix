#!/usr/bin/env python
# -*- coding: utf-8 -*-
# This plugin fixes the xhtml toc location in EPUB3 ebooks
# A bug in iOS iBooks fails to render its toc correctly otherwise
# Only tested with epubs made with Sigil
# Original by djazz; updated for safer save dialog handling

import os
import re
import shutil
import string
import sys
import tempfile
from urllib.parse import urlparse, urlunparse

from lxml import etree
from epub_utils import epub_zip_up_book_contents

try:
    from PySide6.QtWidgets import QApplication, QFileDialog
    HAVE_PYSIDE6 = True
except ImportError:
    HAVE_PYSIDE6 = False
    QApplication = None
    QFileDialog = None
    import tkinter
    import tkinter.filedialog as tkinter_filedialog

_USER_HOME = os.path.expanduser("~")
XHTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
NCX_NAMESPACE = "http://www.daisy.org/z3986/2005/ncx/"
_FILENAME_SANITIZE = re.compile(r'[\xae\0\\|\?\*<":>\+/]')
SELF_CLOSING_P_RE = re.compile(br"\n\n[/]*/>")


def write_file(data, fpath):
    with open(fpath, "wb") as file_obj:
        file_obj.write(data.encode("utf-8"))



def replace_hrefs(root, href, oldnavpath, navpath, doc_type, content):
    fullpath = os.path.join(root, href)
    parser = etree.XMLParser(resolve_entities=False, encoding="utf-8")
    tree = etree.fromstring(content.encode("utf-8"), parser=parser).getroottree()
    did_replacements = False

    if doc_type == 0:
        href_list = tree.findall('.//xhtml:a[@href]', namespaces={"xhtml": XHTML_NAMESPACE})
        olddiff = os.path.normpath(
            os.path.relpath(os.path.join(root, oldnavpath), os.path.join(root, os.path.dirname(href)))
        )
        newdiff = os.path.normpath(
            os.path.relpath(os.path.join(root, navpath), os.path.join(root, os.path.dirname(href)))
        )
        for link in href_list:
            parsed_url = urlparse(link.attrib.get("href"))
            oldhref = os.path.normpath(parsed_url.path)
            if oldhref == olddiff:
                parsed_url = parsed_url._replace(path=newdiff)
                print("in", href, "replace", link.attrib.get("href"), "with", urlunparse(parsed_url))
                link.attrib["href"] = urlunparse(parsed_url)
                did_replacements = True

    elif doc_type == 1:
        href_list = tree.findall('.//xhtml:*[@href]', namespaces={"xhtml": XHTML_NAMESPACE})
        src_list = tree.findall('.//xhtml:*[@src]', namespaces={"xhtml": XHTML_NAMESPACE})
        for link in href_list + src_list:
            attrib = "href" if link.attrib.get("href") is not None else "src"
            raw_value = link.attrib.get(attrib)
            if raw_value is None:
                continue

            parsed_url = urlparse(raw_value)
            oldhref = os.path.normpath(parsed_url.path)
            olddiff = os.path.normpath(os.path.join(os.path.dirname(href), parsed_url.path))
            newdiff = os.path.normpath(os.path.join("Text", os.path.dirname(href), parsed_url.path))
            if oldhref != olddiff or oldhref == ".":
                continue
            if newdiff == os.path.join("Text", href):
                newdiff = href
            parsed_url = parsed_url._replace(path=newdiff)
            print("in", href, "replace", link.attrib.get(attrib), "with", urlunparse(parsed_url))
            link.attrib[attrib] = urlunparse(parsed_url)
            did_replacements = True

    elif doc_type == 2:
        olddiff = os.path.normpath(
            os.path.relpath(os.path.join(root, oldnavpath), os.path.join(root, os.path.dirname(href)))
        )
        newdiff = os.path.normpath(
            os.path.relpath(os.path.join(root, navpath), os.path.join(root, os.path.dirname(href)))
        )
        href_list = tree.findall('.//xml:navPoint/xml:content[@src]', namespaces={"xml": NCX_NAMESPACE})
        for link in href_list:
            parsed_url = urlparse(link.attrib.get("src"))
            oldhref = os.path.normpath(parsed_url.path)
            if oldhref == olddiff:
                parsed_url = parsed_url._replace(path=newdiff)
                print("in", href, "replace", link.attrib.get("src"), "with", urlunparse(parsed_url))
                link.attrib["src"] = urlunparse(parsed_url)
                did_replacements = True

    if not did_replacements:
        return content

    content = etree.tostring(tree, pretty_print=True, xml_declaration=True, encoding="utf-8")
    content = SELF_CLOSING_P_RE.sub(b"\n\n", content).decode("utf-8")
    content = content.replace(chr(160), " ")
    content = content.replace(chr(173), "­")
    with open(fullpath, "wb") as file_obj:
        file_obj.write(content.encode("utf-8"))
    return content



def get_output_path_qt(initial_folder, fname):
    app = QApplication.instance()
    created_app = False
    if app is None:
        app = QApplication(sys.argv)
        created_app = True

    options = QFileDialog.Options()
    fpath, _ = QFileDialog.getSaveFileName(
        None,
        "Save EPUB As...",
        os.path.join(initial_folder, fname),
        "EPUB files (*.epub);;All files (*)",
        options=options,
    )

    if created_app:
        app.quit()

    return fpath



def get_output_path_tk(initial_folder, fname):
    root = tkinter.Tk()
    root.withdraw()
    root.update_idletasks()
    try:
        return tkinter_filedialog.asksaveasfilename(
            title="Save EPUB As...",
            initialfile=fname,
            initialdir=initial_folder,
            defaultextension=".epub",
            filetypes=[("EPUB files", "*.epub"), ("All files", "*.*")],
        )
    finally:
        root.destroy()



def get_output_path(bk):
    if "OUTPUTFILE" in os.environ:
        return os.environ["OUTPUTFILE"]

    try:
        original_path = bk.get_epub_filepath()
    except AttributeError:
        original_path = ""

    if original_path:
        initial_folder = os.path.dirname(original_path)
        doctitle = os.path.splitext(os.path.basename(original_path))[0]
    else:
        initial_folder = _USER_HOME
        doctitle = "filename"

    fname = cleanup_file_name(doctitle) + ".epub"

    if HAVE_PYSIDE6:
        return get_output_path_qt(initial_folder, fname)
    return get_output_path_tk(initial_folder, fname)



def run(bk):
    def ncx_iter():
        for item_id in sorted(bk._w.id_to_mime):
            mime = bk._w.id_to_mime[item_id]
            if mime == "application/x-dtbncx+xml":
                href = bk._w.id_to_href[item_id]
                yield item_id, href

    if bk.epub_version() == "2.0":
        print("EPUB2 doesn't require any fixes")
        return 0

    navid = None
    oldnavpath = None
    for item in bk.manifest_epub3_iter():
        prop = item[3]
        if prop:
            prop = prop.split(" ")
            if "nav" in prop:
                navid = item[0]
                oldnavpath = item[1]
                break

    if not navid:
        print("No XHTML TOC")
        return 1

    fpath = get_output_path(bk)
    if not fpath:
        print("Save cancelled")
        return 1

    temp_dir = tempfile.mkdtemp()
    try:
        bk.copy_book_contents_to(temp_dir)
        root = os.path.join(temp_dir, "OEBPS")

        navpath = os.path.basename(oldnavpath)
        os.rename(os.path.join(root, oldnavpath), os.path.join(root, navpath))
        bk._w.id_to_href[navid] = navpath
        bk._w.modified["OEBPS/content.opf"] = "file"

        guide = bk._w.guide
        for index, item in enumerate(guide):
            if os.path.normpath(item[2]) == os.path.normpath(oldnavpath):
                guide[index] = item[0:2] + tuple([navpath])

        for item_id, href in bk.text_iter():
            replace_hrefs(root, href, oldnavpath, navpath, 1 if item_id == navid else 0, bk.readfile(item_id))

        for item_id, href in ncx_iter():
            replace_hrefs(root, href, oldnavpath, navpath, 2, bk.readfile(item_id))

        if bk.launcher_version() >= 20190927:
            opf_name = os.path.basename(bk.get_opfbookpath())
        else:
            opf_name = bk._w.opfname

        write_file(bk.get_opf(), os.path.join(root, opf_name))
        print("Guide:", bk._w.guide)
        write_file("application/epub+zip", os.path.join(temp_dir, "mimetype"))

        print("Saving EPUB to", fpath)
        epub_zip_up_book_contents(temp_dir, fpath)
        print("Output Conversion Complete")
        return 0

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)



def cleanup_file_name(name):
    substitute = "_"
    one = "".join(char for char in name if char in string.printable)
    one = _FILENAME_SANITIZE.sub(substitute, one)
    one = re.sub(r"\s", "_", one).strip()
    one = re.sub(r"^\.+$", "_", one)
    one = one.replace("..", substitute)

    if one.endswith("."):
        one = one[:-1] + substitute
    if len(one) > 0 and one[0:1] == ".":
        one = substitute + one[1:]
    return one



def main():
    print("I reached main when I should not have\n")
    return -1


if __name__ == "__main__":
    sys.exit(main())