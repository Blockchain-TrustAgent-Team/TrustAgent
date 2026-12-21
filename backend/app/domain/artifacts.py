"""已购分工需要交付的成果类型，供上传校验和执行完成判定共用。"""

KINDS = {
    "data_cleaning": {"cleaned_table", "change_log"},
    "data_analysis": {"analysis"},
    "visualization": {"chart"},
    "insight": {"insight"},
    "report": {"report"},
}
