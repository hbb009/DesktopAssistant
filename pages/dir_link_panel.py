# 目录映射：新建映射、映射记录。嵌在视频处理右列，顶对齐。

from styles.action_buttons import mark_action
import os
import subprocess
import ctypes

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QListWidget, QCheckBox, QFileDialog, QSizePolicy,
)

from styles.style_all import (
    PAGE_ROW_GAP,
    TEXT_STYLE,
    LINEEDIT_STYLE,
    install_card_title,
    restyle_card_title,
    restyle_card_frame,
    make_card,
    apply_folder_path_edit,
    restyle_folder_path_edit,
    apply_medium_button,
    apply_transparent_surface,
    theme,
    tk,
    CARD_TOP_GAP,
    CARD_LEFT_GAP,
    CARD_RIGHT_GAP,
    CARD_BOTTOM_GAP,
    CARD_TITLE_BODY_GAP,
)

TEXT_STYLE_T = TEXT_STYLE + "background: transparent;"


def _is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def _run_mklink(link_path: str, target_path: str) -> tuple[bool, str]:
    """执行 mklink /D。用列表传参，避免中文和空格被 shell 拆开。"""
    try:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/D", link_path, target_path],
            capture_output=True,
            encoding="gbk",
            errors="replace",
        )
        stdout = result.stdout.strip()
        stderr = result.stderr.strip()
        if result.returncode == 0:
            return True, stdout or "命令执行成功"
        return False, stderr or stdout or f"返回码：{result.returncode}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


class DirLinkPanel(QWidget):
    """新建映射在上，映射记录在下。高度跟内容走，由外层顶对齐。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        apply_transparent_surface(self, "DirLinkPanel")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.setAcceptDrops(True)
        self._theme_titles = []
        self._cards = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(PAGE_ROW_GAP)

        form = make_card("CardDirLinkCreate")
        self._cards.append(form)
        form_lay = QVBoxLayout(form)
        form_lay.setSpacing(CARD_TITLE_BODY_GAP)
        form_lay.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        self._theme_titles.append(install_card_title(form, form_lay, "新建映射"))

        body = QWidget()
        body.setObjectName("DirLinkCreateBody")
        body.setStyleSheet("#DirLinkCreateBody{background:transparent;border:none;}")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(6)
        form_lay.addWidget(body)

        lbl_src = QLabel("源目录（真实路径）")
        lbl_src.setStyleSheet(TEXT_STYLE_T)
        body_lay.addWidget(lbl_src)
        row = QHBoxLayout()
        self.src_path = QLineEdit()
        self.src_path.setMinimumWidth(0)
        self._src_path_icon_action = apply_folder_path_edit(self.src_path)
        self.src_path.setPlaceholderText("D:\\实际存放内容的文件夹")
        self.src_path.textChanged.connect(self._update_preview)
        btn_src = apply_medium_button(QPushButton("浏览"))
        btn_src.clicked.connect(self._choose_src)
        row.addWidget(self.src_path, 1)
        row.addWidget(btn_src)
        body_lay.addLayout(row)

        lbl_dst = QLabel("链接位置（新路径）")
        lbl_dst.setStyleSheet(TEXT_STYLE_T)
        body_lay.addWidget(lbl_dst)
        row = QHBoxLayout()
        self.dst_path = QLineEdit()
        self.dst_path.setMinimumWidth(0)
        self._dst_path_icon_action = apply_folder_path_edit(self.dst_path)
        self.dst_path.setPlaceholderText("C:\\Users\\...\\想要访问的路径名称")
        self.dst_path.textChanged.connect(self._update_preview)
        btn_dst = apply_medium_button(QPushButton("浏览"))
        btn_dst.clicked.connect(self._choose_dst)
        row.addWidget(self.dst_path, 1)
        row.addWidget(btn_dst)
        body_lay.addLayout(row)

        row = QHBoxLayout()
        lbl_cmd = QLabel("将执行：")
        lbl_cmd.setStyleSheet(TEXT_STYLE_T)
        self.cmd_preview = QLineEdit()
        self.cmd_preview.setMinimumWidth(0)
        self.cmd_preview.setStyleSheet(LINEEDIT_STYLE)
        self.cmd_preview.setReadOnly(True)
        self.cmd_preview.setPlaceholderText("填写路径后自动显示命令")
        row.addWidget(lbl_cmd)
        row.addWidget(self.cmd_preview, 1)
        body_lay.addLayout(row)

        row = QHBoxLayout()
        self.cb_admin = QCheckBox("以管理员权限执行（推荐）")
        self.cb_admin.setStyleSheet(TEXT_STYLE_T)
        self.cb_admin.setChecked(True)
        row.addWidget(self.cb_admin)
        row.addStretch(1)
        self.btn_run = apply_medium_button(QPushButton("创建映射"))
        mark_action(self.btn_run)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self._create_link)
        row.addWidget(self.btn_run)
        body_lay.addLayout(row)
        lay.addWidget(form)

        log_card = make_card("CardDirLinkLog")
        self._cards.append(log_card)
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(CARD_LEFT_GAP, CARD_TOP_GAP, CARD_RIGHT_GAP, CARD_BOTTOM_GAP)
        log_lay.setSpacing(CARD_TITLE_BODY_GAP)
        self._theme_titles.append(install_card_title(log_card, log_lay, "映射记录"))
        self.list = QListWidget()
        self.list.setAttribute(Qt.WA_StyledBackground, True)
        self.list.setMinimumHeight(140)
        self.list.setMaximumHeight(220)
        self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        log_lay.addWidget(self.list)
        lay.addWidget(log_card)

        admin_hint = (
            "当前已是管理员权限"
            if _is_admin()
            else "当前为普通权限。系统盘映射请勾选「以管理员权限执行」"
        )
        self.list.addItem("目录映射已就绪")
        self.list.addItem(admin_hint)
        self.refresh_theme()
        try:
            theme.changed.connect(self.refresh_theme)
        except Exception:
            pass

    def dragEnterEvent(self, event):
        event.acceptProposedAction()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        """这一块不抽音轨。视频拖放仍由左边和空白处接收。"""
        event.acceptProposedAction()

    def refresh_theme(self, *_):
        for lbl in self._theme_titles:
            restyle_card_title(lbl)
        for card in self._cards:
            restyle_card_frame(card)
        self.list.setStyleSheet(f"QListWidget{{color:{tk('text_mut')};}}")
        restyle_folder_path_edit(self.src_path, getattr(self, "_src_path_icon_action", None))
        restyle_folder_path_edit(self.dst_path, getattr(self, "_dst_path_icon_action", None))

    def export_settings(self) -> dict:
        return {"run_as_admin": bool(self.cb_admin.isChecked())}

    def apply_settings(self, data: dict):
        if not isinstance(data, dict) or "run_as_admin" not in data:
            return
        self.cb_admin.blockSignals(True)
        self.cb_admin.setChecked(bool(data.get("run_as_admin")))
        self.cb_admin.blockSignals(False)

    def _choose_src(self):
        folder = QFileDialog.getExistingDirectory(self, "选择源目录（真实文件夹）")
        if folder:
            self.src_path.setText(os.path.normpath(folder))

    def _choose_dst(self):
        folder = QFileDialog.getExistingDirectory(self, "选择链接位置的父目录")
        if not folder:
            return
        src = self.src_path.text().strip()
        name = os.path.basename(src) if src else "新链接"
        self.dst_path.setText(os.path.join(os.path.normpath(folder), name))

    def _update_preview(self):
        src = self.src_path.text().strip()
        dst = self.dst_path.text().strip()
        self.btn_run.setEnabled(bool(src and dst) and os.path.isdir(src) and not os.path.lexists(dst))
        if src and dst:
            self.cmd_preview.setText(f'mklink /D "{dst}" "{src}"')
        else:
            self.cmd_preview.clear()

    def _create_link(self):
        src = self.src_path.text().strip()
        dst = self.dst_path.text().strip()
        if not src or not dst:
            self.list.addItem("源目录和链接位置均不能为空")
            return
        if not os.path.isdir(src):
            self.list.addItem(f"源目录不存在：{src}")
            return
        if os.path.islink(dst):
            self.list.addItem(f"该路径已是软链接，请先删除再重建：{dst}")
            return
        if os.path.exists(dst):
            self.list.addItem("链接位置已存在真实文件夹，mklink 无法覆盖")
            self.list.addItem(f"请先删除或改名后再映射：{dst}")
            return

        parent = os.path.dirname(dst)
        if parent and not os.path.isdir(parent):
            try:
                os.makedirs(parent, exist_ok=True)
                self.list.addItem(f"已自动创建父目录：{parent}")
            except Exception as exc:
                self.list.addItem(f"无法创建父目录 {parent}：{exc}")
                return
        elif parent:
            self.list.addItem(f"父目录已存在：{parent}")

        cmd = f'mklink /D "{dst}" "{src}"'
        self.list.addItem(f"执行：{cmd}")
        if self.cb_admin.isChecked() and not _is_admin():
            try:
                ret = ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", "cmd.exe",
                    f"/c {cmd} && pause",
                    None, 1,
                )
                if ret > 32:
                    self.list.addItem("已请求管理员权限，请在弹出的 CMD 窗口中确认")
                else:
                    self.list.addItem(f"提权失败（ShellExecute 返回 {ret}），请手动以管理员运行")
            except Exception as exc:
                self.list.addItem(f"提权异常：{type(exc).__name__}: {exc}")
            self.list.scrollToBottom()
            return

        ok, msg = _run_mklink(dst, src)
        if ok:
            self._update_preview()
            self.list.addItem(f"创建成功：{msg}")
            self.list.addItem(f"链接：{dst}  →  {src}")
        else:
            self.list.addItem(f"创建失败：{msg}")
            if "语法不正确" in msg or "syntax" in msg.lower():
                self.list.addItem("可能原因：父目录不存在，或链接位置路径有误")
            elif "拒绝访问" in msg or "Access" in msg:
                self.list.addItem("可能原因：权限不足，请以管理员身份运行程序")
        self.list.scrollToBottom()
