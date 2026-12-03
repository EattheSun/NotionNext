(() => {
  const get = id => document.getElementById(id)
  const dialog = get('navigationDialog')
  const status = get('navigationStatus')
  const fields = get('navigationFields')
  const save = get('saveNavigation')
  let items = [], version, opening = 0
  function render() {
    const rows = get('navigationRows')
    rows.replaceChildren()
    for (const item of items) {
      const row = document.createElement('div')
      row.className = 'navEntry'
      rows.append(row)
      function field(text, control) {
        const label = document.createElement('label')
        label.append(text, control)
        row.append(label)
        return label
      }
      for (const [key, text] of [['label','名称'], ['href','链接']]) {
        const input = document.createElement('input')
        input.value = item[key]
        input.required = key === 'label'
        input.maxLength = key === 'label' ? 40 : 2048
        input.oninput = () => {item[key] = input.value}
        if (key === 'label') input.onchange = () => {
          for (const option of rows.querySelectorAll('option')) {
            if (option.value === item.id) option.textContent = input.value
          }
        }
        field(text, input)
      }
      const parent = document.createElement('select')
      parent.add(new Option('一级菜单',''))
      for (const other of items.filter(x => !x.parentId && x !== item)) {
        parent.add(new Option(other.label, other.id))
      }
      parent.disabled = items.some(x => x.parentId === item.id)
      parent.value = item.parentId || ''
      parent.onchange = () => { item.parentId = parent.value || null; render() }
      field('上级', parent)
      const enabled = document.createElement('input')
      enabled.type = 'checkbox'
      enabled.checked = item.enabled
      enabled.onchange = () => { item.enabled = enabled.checked }
      field('显示',enabled).className = 'navEnabled'
      const controls = document.createElement('div')
      row.append(controls)
      const siblings = items.filter(x => x.parentId === item.parentId)
      for (const [step,label] of [[-1,'上移'],[1,'下移']]) {
        const other = siblings[siblings.indexOf(item) + step]
        const button = document.createElement('button')
        button.type = 'button'
        button.textContent = label
        button.disabled = !other
        button.onclick = () => {
          const a = items.indexOf(item), b = items.indexOf(other)
          ;[items[a], items[b]] = [items[b], items[a]]
          render()
        }
        controls.append(button)
      }
    }
  }
  get('editNavigation').onclick = async () => {
    if (location.protocol === 'file:') {location.href='http://127.0.0.1:18763/';return}
    const request = ++opening
    dialog.showModal()
    fields.disabled = save.disabled = true
    items = []
    render()
    status.textContent = '正在读取菜单…'
    try {
      const response = await fetch('/api/site-navigation',{cache:'no-store'})
      if (!response.ok) throw Error()
      const data = await response.json()
      if (request !== opening) return
      items = data.items; version = data.version
      render()
      status.textContent = ''
      fields.disabled = save.disabled = false
    } catch { if(request === opening) status.textContent = '无法读取导航，请关闭后重新打开。' }
  }
  get('addNavigation').onclick = () => {
    items.push({id:crypto.randomUUID(),label:'',href:'',parentId:null,enabled:true})
    render()
    get('navigationRows').lastElementChild.querySelector('input').focus()
  }
  get('closeNavigation').onclick = () => dialog.close()
  get('navigationForm').onsubmit = async event => {
    event.preventDefault()
    const request = opening
    fields.disabled = save.disabled = true
    try {
      const response = await fetch('/api/site-navigation',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({version,items})})
      const data = await response.json()
      if (request !== opening) return
      if (!response.ok) throw Error(data.error || '保存失败，请重试。')
      version = data.version
      items = data.items
      render()
      status.textContent = '已保存，下次生成官网候选版本时使用。'
    } catch(error) {if(request===opening) status.textContent=error.message}
    finally {if(request===opening) fields.disabled = save.disabled = false}
  }
})()
