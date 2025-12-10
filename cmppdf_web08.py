from flask import Flask, request, render_template_string, send_file, url_for
import fitz  # PyMuPDF
import difflib
import io
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
import os
from difflib import SequenceMatcher
#import magic
import mimetypes
import numpy as np
from skimage.metrics import structural_similarity
import cv2

app = Flask(__name__, static_folder='static')

HTML_TEMPLATE = '''
<!doctype html>
<html>
<head>
    <title>PDF Comparison Tool</title>
    <style>
        .container { display: flex; gap: 20px; width: 1500px;}
        .pdf-viewer { width: 100%; height: 400px; border: 1px solid #ccc; }
        .diff-box { margin-top: 20px; font-family: monospace; white-space: pre-wrap; }
        .added { color: green; }
        .removed { color: red; }
        /* 卡片式区块 */
        .card-section {
               background: white;
               border-radius: 8px;
               box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
               padding: 25px;
               margin-bottom: 30px;
               transition: transform 0.3s ease;
             }
        .card-section:hover {
               transform: translateY(-5px);
            }
    </style>
</head>

<body>
 <section class="card-section">
    <h2>Upload Two PDF Files for Comparison</h2>
    <form method="post" enctype="multipart/form-data">
        <label>PDF File 1:</label><br>
        <input type="file" name="file1"><br><br>
        <label>PDF File 2:</label><br>
        <input type="file" name="file2"><br><br>
        <input type="submit" value="Compare">
    </form>
 </section>

<section class="card-section">
    {% if show_iframe %}
    <h3>PDF Previews</h3>
    <div class="container">
        <!-- 在URL中添加一个标志参数，例如 enableSync=1 -->
        <iframe id="pdf1" class="pdf-viewer" src="{{ url_for('static', filename='pdfjs-5.4.394/web/viewer.html') }}?file={{ url_for('static', filename='PDF1_diff.pdf') }}&enableSync=1"></iframe>
        <iframe id="pdf2" class="pdf-viewer" src="{{ url_for('static', filename='pdfjs-5.4.394/web/viewer.html') }}?file={{ url_for('static', filename='PDF2_diff.pdf') }}&enableSync=1"></iframe>
        
        <script>
            const iframe1 = document.getElementById('pdf1');
            const iframe2 = document.getElementById('pdf2');
            let isSyncing = false;
            const syncTimeout = 10; // 避免同步循环

            // --- 步骤 1: 在主页面监听来自 iFrame 的消息 ---
            window.addEventListener('message', function(event) {
                // 确保消息来自预期的源（同源）
                if (event.origin !== window.location.origin) return;

                const data = event.data;
                if (data && data.type === 'pdfSyncScroll') {
                    // 确定是哪个 iframe 发送的消息，并找到目标 iframe
                    const sourceIframe = event.source;
                    const targetIframe = (sourceIframe === iframe1.contentWindow) ? iframe2 : iframe1;

                    // 使用 isSyncing 标志避免同步循环反馈
                    if (!isSyncing) {
                        isSyncing = true;
                        // --- 步骤 2: 将滚动位置发送给目标 iframe ---
                        targetIframe.contentWindow.postMessage({
                            type: 'pdfSyncScrollTo',
                            top: data.top,
                            left: data.left
                        }, window.location.origin);
                        
                        // 延迟重置标志，确保在下一个事件触发前完成同步
                        setTimeout(() => { isSyncing = false; }, syncTimeout);
                    }
                }
            });

            // --- 步骤 3: 注入脚本到 iFrame，使其开始发送和接收消息 ---
            function injectSyncScript(iframe) {
                const script = document.createElement('script');
                script.textContent = `
                    (function() {
                        const container = document.getElementById('viewerContainer');

                        // 发送滚动事件给父窗口
                        container.addEventListener('scroll', function() {
                            window.parent.postMessage({
                                type: 'pdfSyncScroll',
                                top: container.scrollTop,
                                left: container.scrollLeft
                            }, window.location.origin);
                        });

                        // 接收父窗口的滚动指令
                        window.addEventListener('message', function(event) {
                            if (event.origin !== window.location.origin) return;
                            const data = event.data;
                            if (data && data.type === 'pdfSyncScrollTo') {
                                // 直接设置滚动位置
                                container.scrollTop = data.top;
                                container.scrollLeft = data.left;
                            }
                        });
                    })();
                `;
                // 将脚本注入到 iFrame 内部的 document body 中
                iframe.contentDocument.body.appendChild(script);
            }

            // 当 iFrame 完全加载后，注入脚本
            iframe1.onload = () => injectSyncScript(iframe1);
            iframe2.onload = () => injectSyncScript(iframe2);

        </script>
    </div>
    {% endif %}
</section>



 <section class="card-section">
    {% if differences %}
    <h3>Text Differences</h3>
    {% for page_num, diff in differences.items() %}
        <div class="diff-box">
            <strong>Page {{ page_num + 1 }}:</strong><br>
            {% for line in diff %}
                {% if line.startswith('+ ') %}
                    <span class="added">{{ line }}</span><br>
                {% elif line.startswith('- ') %}
                    <span class="removed">{{ line }}</span><br>
                {% else %}
                    {{ line }}<br>
                {% endif %}
            {% endfor %}
        </div>
    {% endfor %}
    <br>
        <a href="{{ url_for('download_report') }}">Download Comparison Report</a>
    {% endif %}
</section>
</body>
</html>
'''

report_buffer = io.BytesIO()

def page_similarity(text1, text2):
    return SequenceMatcher(None, text1, text2).ratio()

def extract_text_by_page(pdf_path):
    doc = fitz.open(pdf_path)
    return [page.get_text() for page in doc]

def extract_text_images(pdf_path):
    doc = fitz.open(pdf_path)
    #page_count = doc.page_count
    #print("Current page count in doc:", page_count)
    # 获取文件格式
    #file_type = doc.metadata.get("format", "Unknown")
    #print("File format:", file_type)
    # 获取文件属性（metadata）
    #pdf_metadata = doc.metadata
    #print("File metadata:", pdf_metadata)

    pages = []
    images = []
    #for page in doc:
    for i, page in enumerate(doc):
        text = page.get_text()
        #print(f"Page {i+1} text:", text[:200])  # 打印前200字符
       # images = page.get_images(full=True)

###----king_debug_start
        for img in page.get_images():
            xref = img[0]
            pix = fitz.Pixmap(doc, xref)
            #print(f"Extracted image with { pix.n , pix.h , pix.w } components.")
            if pix.n >= 4:  # CMYK转换
                if pix.n >= 5:
                   pix = fitz.Pixmap(fitz.csRGB, pix)
                img_np = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)
            elif pix.n == 3:
                img_np = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
            images.append(img_np)
####--king_debug_end

        pages.append({'text': text, 'images': images})
    #return pages, page_count, pdf_metadata
    return pages, doc.metadata
    #return pages, doc.page_count, doc.metadata

def compare_images(img1, img2):
    """使用SSIM和像素差异进行比对"""
    # 转为灰度图
    #cv2.imshow('Original Image', img1)
    #cv2.waitKey(0)
    gray1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY)
    #cv2.imshow('Gray Image', gray1)
    #cv2.waitKey(0)
    #cv2.imshow('Original Image', img2)
    #cv2.waitKey(0)
    gray2 = cv2.cvtColor(img2, cv2.COLOR_BGR2GRAY)
    #cv2.imshow('Gray Image', gray2)
    #cv2.waitKey(0)
    
    # 计算结构相似性
    #print(f"gray1.shape = {gray1.shape}, gray2.shape = {gray2.shape}")

    h = min(gray1.shape[0], gray2.shape[0])
    w = min(gray1.shape[1], gray2.shape[1])

    gray1_cropped = gray1[:h, :w]
    gray2_cropped = gray2[:h, :w]

    #score, diff = structural_similarity(gray1, gray2, full=True)
    score, diff = structural_similarity(gray1_cropped, gray2_cropped, full=True)
    diff = (diff * 255).astype("uint8")
    
    # 阈值处理差异区域
    thresh = cv2.threshold(diff, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    contours = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    
    # 标注差异区域
    highlighted = img1.copy()
    for c in contours:
        x,y,w,h = cv2.boundingRect(c)
        cv2.rectangle(highlighted, (x,y), (x+w,y+h), (0,0,255), 2)
    
    return highlighted, score

def compare_texts(text1, text2):
    diff = difflib.ndiff(text1.splitlines(), text2.splitlines())
    return [line for line in diff if line.startswith('+ ') or line.startswith('- ')]

def xcompare_texts(texts1, texts2):
    differences1 = []
    differences2 = []
    max_pages = max(len(texts1), len(texts2))
    for i in range(max_pages):
        text1 = texts1[i] if i < len(texts1) else ""
        text2 = texts2[i] if i < len(texts2) else ""
        matcher = SequenceMatcher(None, text1, text2)
        diff1 = []
        diff2 = []
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag == 'replace':
                diff1.append(("replace", text1[a:b]))
                diff2.append(("replace", text2[c:d]))
            elif tag == 'delete':
                diff1.append(("delete", text1[a:b]))
            elif tag == 'insert':
                diff2.append(("insert", text2[c:d]))
        differences1.append(diff1)
        differences2.append(diff2)
    return differences1, differences2

def generate_report(differences):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    c.setFont("Helvetica", 10)
    y = height - 40
    for page_num, diff in differences.items():
       # c.drawString(30, y, f"Page {page_num + 1} Differences:")
       # print(f"page_num type: {type(page_num)}, value: {page_num}")
        if isinstance(page_num, int):
              page_numx = int(page_num)
              c.drawString(30, y, f"Page"+str(page_numx + 1) +" Differences:")
        else:
              c.drawString(30, y, f"{page_num} Differences:")
        y -= 20
        for line in diff:
            if y < 40:
                c.showPage()
                c.setFont("Helvetica", 10)
                y = height - 40
            c.drawString(50, y, line[:100])
            y -= 15
        y -= 10
    c.save()
    buffer.seek(0)
    return buffer

def Kcreate_diff_pdf(differences, output_path, org_path,label):
    doc = fitz.open()
    #doc = fitz.open(org_path)
    #for pages in org_doc:
        #page = doc.new_page(width=pages.rect.width, height=pages.rect.height)
        #page.show_pdf_page(pages.rect, org_path, pages.number)

        # 在页面右上角添加标识信息
        #page.insert_text((450, 50), "标识：已比对", fontsize=12, color=(1, 0, 0), overlay=True)

    for page_diffs_list in differences.items():
        print("page_diffs_list:", page_diffs_list)
        page = doc.new_page()
        y = 50
        for page_diffs in page_diffs_list:  # 这是一个列表
          print("page_diffs:", page_diffs)
          for tag, text in page_diffs:
            if tag == 'replace':
                page.insert_text((50, y), f"{label} 替换内容: {text}", fontsize=10, color=(1, 0, 0))
                y += 30
            elif tag == 'delete':
                page.insert_text((50, y), f"{label} 删除内容: {text}", fontsize=10, color=(0, 0, 1))
                y += 30
            elif tag == 'insert':
                page.insert_text((50, y), f"{label} 插入内容: {text}", fontsize=10, color=(0, 0.5, 0))
                y += 30
    doc.save(output_path)

def xcreate_diff_pdf(differences_dict, output_path, org_path, label):
    # 查找字段位置
    doc_org = fitz.open(org_path)
    try: # 将 doc_org 的打开和保存操作放在一个大的 try/finally 块中，确保关闭

        for page_num, page_diffs_list in differences_dict.items():
            # 确保页码有效
            if page_num >= len(doc_org):
                print(f"Warning: Page number {page_num} is out of range.")
                continue

            pages = doc_org[page_num]

            for page_diffs in page_diffs_list:
                # 假设 page_diffs 是一个列表，里面的元素是元组，例如 [('tag', 'text')]
                # 您之前的代码是错的： for text in page_diffs:
                # 正确做法：
                for item in page_diffs:
                    # 检查 item 是否为元组，并提取文本
                    if isinstance(item, tuple) and len(item) > 1:
                        text_to_search = item[1] # 提取元组的第二个元素作为文本
                    elif isinstance(item, str):
                         text_to_search = item # 如果它只是一个字符串
                    else:
                        print(f"Warning: Unexpected data format in page_diffs: {item}")
                        continue

                    # 确保 text_to_search 非空
                    if not text_to_search.strip():
                         continue

                    try:
                        # 使用正确的字符串参数进行搜索
                        rects = pages.search_for(text_to_search)
                        print("king_testing searching for text:", text_to_search, "from page:", page_num)
                        print("king_testingxxx found rects:", rects)

                        if rects:
                            for rect in rects:
                                pages.add_highlight_annot(rect)
                                pages.add_rect_annot(rect)

                    except Exception as e:
                        # 捕获 fitz 搜索中可能出现的其他异常（如编码错误）
                        print(f"ERROR: Error during search for text '{text_to_search}' on Page#{page_num}")
                        print(f"Exception Message:{e}")

        doc_org.save(output_path)
        print(f"Successfully saved annotated PDF to {output_path}")

    except Exception as e:
        print(f"An error occurred during PDF processing: {e}")
    finally:
        # 确保文档最终被关闭，释放资源
        doc_org.close()

def uxcreate_diff_pdf(differences_dict, output_path,org_path,label):
    # 查找字段位置
    doc_org = fitz.open(org_path)
    for page_num, page_diffs_list in differences_dict.items(): 
         for page_diffs in page_diffs_list:  # 这是一个列表
            #for tag, text in page_diffs:    # 这是元组
            for text in page_diffs:    # 这是元组
                 #for pages in doc_org:
                 try:
                    pages = doc_org[page_num]
                       #xpage = doc_org.new_page(width=pages.rect.width, height=pages.rect.height)
                       #xpage.show_pdf_page(pages.rect, org_path, pages.number)
                       #xpage.set_rotation(pages.rotation)  # 保持原始页面的旋转
                    rects = pages.search_for(text)
                    print("king_testing searching for text:", text,"from page:", page_num)
                    print("king_testingxxx found rects:", rects)
                    if rects:
                        for rect in rects:
                            #print("king_testing found rect:", rect)
                            pages.add_highlight_annot(rect)
                            pages.add_rect_annot(rect)
                           # pages.draw_rect(rect)
                           # pages.insert_textbox(rect, "← Differences", fontsize=28, color=(1, 0, 0))
                           # 在页面右上角添加标识信息
                           #pages.insert_text((400, 200), "Compared!", fontsize=60, color=(1, 0, 0), overlay=True)

                 except Exception as e:
                    print(f"ERROR: CANNOT ACCESS Page#{page_num}")
                    print(f"Exception Message:{e}")
    
                # except ValueError as e:
                #    print(f"ERROR: CANNOT ACCESS Page#{page_num}")
                #    print(f"ERROR Value:{e}")
                # finally:
                   # 确保关闭文档
                #    doc_org.close()

    doc_org.save(output_path)   


def xxcreate_diff_pdf(differences_dict, output_path,org_path,label):

    # 加载支持中文的字体
    #font_path = str("C:\Windows\Fonts\simsunb.ttf")  # 替换为你本地的字体路径
    #font = fitz.Font(fontfile=font_path)

    # 查找字段位置
    search_term = "Automatically follow players"

    # 在找到的位置添加高亮标记
    #for rect in rects:
    #    page.add_highlight_annot(rect)
    #    page.insert_textbox(rect, "← 这是目标字段", fontsize=8, color=(1, 0, 0))


    doc_org = fitz.open(org_path)
    for page_num, page_diffs_list in differences_dict.items(): 
        for page_diffs in page_diffs_list:  # 这是一个列表
            for tag, text in page_diffs:    # 这是元组
                 #for pages in doc_org:
                    pages = doc_org[page_num]
                       #xpage = doc_org.new_page(width=pages.rect.width, height=pages.rect.height)
                       #xpage.show_pdf_page(pages.rect, org_path, pages.number)
                       #xpage.set_rotation(pages.rotation)  # 保持原始页面的旋转
                    rects = pages.search_for(text)
                    if rects:
                        for rect in rects:
                            pages.add_highlight_annot(rect)
                #pages.insert_textbox(rect, "← Target Field", fontsize=8, color=(1, 0, 0))
        # 在页面右上角添加标识信息
        #pages.insert_text((400, 200), "Compared!", fontsize=60, color=(1, 0, 0), overlay=True)
    doc_org.save(output_path+"_temp.pdf")   

    doc = fitz.open()
    for page_num, page_diffs_list in differences_dict.items():
    #for page_diffs_list in differences_dict.items():
        #print("page_diffs_list:", page_diffs_list)
        #print("page_num type: ", type(page_num), "value:", page_num)
        page = doc.new_page()
        y = 50
        for page_diffs in page_diffs_list:  # 这是一个列表
            for tag, text in page_diffs:    # 这是元组
               # print("king_testing tag:", tag, "text:", text)
                if tag == 'replace':
                    page.insert_text((50, y), f"{label} replace: {text}", fontsize=30, color=(1, 0, 0))
                    #page.insert_text((50, y), f"{label} replace: {text}", fontsize=30, font=font, color=(1, 0, 0))
                    # 使用 insert_textbox 方法插入多行文本
                   # rect = fitz.Rect(50, 100, 500, 200)
                   # page.insert_textbox(rect, text, fontsize=30, font=font, color=(0, 0, 0))

                    y += 30
                elif tag == 'delete':
                    page.insert_text((50, y), f"{label} delete: {text}", fontsize=30, color=(0, 0, 1))
                    y += 30
                elif tag == 'insert':
                    page.insert_text((50, y), f"{label} insert: {text}", fontsize=30, color=(0, 0.5, 0))
                    y += 30
    doc.save(output_path)

def create_diff_pdf(differences_dict, output_path, label):
    doc = fitz.open()
    for page_num, page_diffs_list in differences_dict.items():
    #for page_diffs_list in differences_dict.items():
        page = doc.new_page()
        y = 50
        for page_diffs in page_diffs_list:  # 这是一个列表
            for tag, text in page_diffs:    # 这是元组
               # print("king_testing tag:", tag, "text:", text)
                if tag == 'replace':
                    page.insert_text((50, y), f"{label} 替换内容: {text}", fontsize=10, color=(1, 0, 0))
                    y += 30
                elif tag == 'delete':
                    page.insert_text((50, y), f"{label} 删除内容: {text}", fontsize=10, color=(0, 0, 1))
                    y += 30
                elif tag == 'insert':
                    page.insert_text((50, y), f"{label} 插入内容: {text}", fontsize=10, color=(0, 0.5, 0))
                    y += 30
    doc.save(output_path)

#---king_test_start

app = Flask(__name__)
UPLOAD_FOLDER = 'static'
#app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
#app.config['UPLOAD_FOLDER'] = os.path.join(os.getcwd(), 'static', 'uploads')
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
#app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')

#---king_test_end

@app.route('/', methods=['GET', 'POST'])
def upload_files():
    global report_buffer
    differences = {}
    diffs1 = {}
    diffs2 = {}
    show_iframe = False

    if request.method == 'POST':
        file1 = request.files['file1']
        mime_type, _ = mimetypes.guess_type(file1.filename)
        if mime_type != 'application/pdf':
            #return f"Error: The first uploaded file {file1.filename} is not a valid PDF."
            return f'<span style="color:red;">Error: The first uploaded file {file1.filename} is not a valid PDF.</span>'
       #print("MIME 类型:", mime_type)

        #print("File1:", file1)
        file2 = request.files['file2']
        #print("File2:", file2)
        mime_type, _ = mimetypes.guess_type(file2.filename)
        if mime_type != 'application/pdf':
            return f'<span style="color:red;">Error: The second uploaded file {file2.filename} is not a valid PDF.</span>'
        #print("MIME 类型:", mime_type)

        if file1 and file2:
            #os.makedirs('static', exist_ok=True)
            #file1_path = os.path.join('static', 'pdf1.pdf')
            #print("file1.filename:", file1.filename)
            #print("file2.filename:", file2.filename)
            file1_path = os.path.join(app.config['UPLOAD_FOLDER'], file1.filename)
            #file2_path = os.path.join('static', 'pdf2.pdf')
            file2_path = os.path.join(app.config['UPLOAD_FOLDER'], file2.filename)
            #print("file1_path:", file1_path)
            #print("file2_path:", file2_path)
            file1.save(file1_path)
            file2.save(file2_path)

            pages1 , pdf1_metadata = extract_text_images(file1_path)
            pages2 , pdf2_metadata = extract_text_images(file2_path)
           # print("PDF1 page count: \n\t", pdf1_pagecnt," \nPDF1 metadata:\n", pdf1_metadata)
           # print("PDF2 page count: \n\t", pdf2_pagecnt," \nPDF2 metadata:\n", pdf2_metadata)

            #if pdf1_pagecnt != pdf2_pagecnt:
            #    differences['page_counta'] = [f"PDF1 has {pdf1_pagecnt} pages, PDF2 has {pdf2_pagecnt} pages."]

            if pdf1_metadata != pdf2_metadata:
                differences[9999999999990] = [f"PDF1 metadata: {pdf1_metadata}", f"PDF2 metadata: {pdf2_metadata}"]

            if len(pages1) != len(pages2):
                differences[9999999999991] = [f"PDF1 has {len(pages1)} pages, PDF2 has {len(pages2)} pages."]

            min_pages = min(len(pages1), len(pages2))
            max_pages = max(len(pages1), len(pages2))

            #pdoc1 = fitz.open(file1_path)
            #pdoc2 = fitz.open(file2_path)
            for i in range(min_pages):
            #for i in range(max_pages):

            ##--Compare Texts
              # if pages1[i]['text'] and pages2[i]['text']:
                  sim = page_similarity(pages1[i]['text'], pages2[i]['text'])
                  #sim_image=page_similarity(str(pages1[i]['images']), str(pages2[i]['images']))
                  # print(f"Page {i+1} similarity: {sim:.2f}")
                  if sim < 1.00:
                     #
                     differences[i] = compare_texts(pages1[i]['text'], pages2[i]['text'])
                     diffs1[i],diffs2[i] =xcompare_texts([pages1[i]['text']], [pages2[i]['text']])

            #--compare Images
                 # print("king debugging of pages.images type:",type(pages1[i]['images']),"king debugging of pages.images length:",len(pages1[i]['images']))
                 # print("king debugging of pages.images[0] type:",type(pages1[i]['images'][0]),"king debugging of pages.images length:",len(pages1[i]['images'][0]))
                  if pages1[i]['images'] and pages2[i]['images']:
                      for j in range(min(len(pages1[i]['images']), len(pages2[i]['images']))):
                          result_img, similarity = compare_images(pages1[i]['images'][j], pages2[i]['images'][j])
                         # print(f"Page {i+1} Image {j+1} similarity: {similarity:.2%}")
            if min_pages < max_pages:
                for i in range(min_pages, max_pages):
                    if len(pages1) > len(pages2):
                        differences[i] = [f"- {line}" for line in pages1[i]['text'].splitlines()]
                        diffs1[i],diffs2[i] =xcompare_texts([pages1[i]['text']], [""])
                    else:
                        differences[i] = [f"+ {line}" for line in pages2[i]['text'].splitlines()]
                        diffs1[i],diffs2[i] =xcompare_texts([""], [pages2[i]['text']])
              # elif pages1[i]['text'] and not pages2[i]['text']:
              #       differences[i] = [f"- {line}" for line in pages1[i]['text'].splitlines()]
              #       diffs1[i],diffs2[i] =xcompare_texts([pages1[i]['text']], [""])
              # elif not pages1[i]['text'] and pages2[i]['text']:
              #       differences[i] = [f"+ {line}" for line in pages2[i]['text'].splitlines()]
              #       diffs1[i],diffs2[i] =xcompare_texts([""], [pages2[i]['text']])
                #text_diff = compare_texts(pages1[i]['text'], pages2[i]['text'])
                #if text_diff:
                #    differences[i] = text_diff
            

            report_buffer = generate_report(differences)
            show_iframe = True

   # print("Request method:", request.method)
    #print("File1:", file1.filename)
    #print("File2:", file2.filename)
    #print("Differences found:", differences)
    #print("Diffs1 found:", diffs1)
    #print("Diffs2 found:", diffs2)
    PDF1_diff=os.path.join(app.config['UPLOAD_FOLDER'], "PDF1_diff.pdf")
    PDF2_diff=os.path.join(app.config['UPLOAD_FOLDER'], "PDF2_diff.pdf")
    if diffs1 and diffs2:
        xcreate_diff_pdf(diffs1, PDF1_diff, file1_path, "PDF1")
        xcreate_diff_pdf(diffs2, PDF2_diff, file2_path, "PDF2")
        #create_diff_pdf(diffs1, PDF1_diff, "PDF1")
        #create_diff_pdf(diffs2, PDF2_diff, "PDF2")

    #differences = {str(k): v for k, v in differences.items()}

    #return render_template_string(HTML_TEMPLATE, differences=differences, show_iframe=show_iframe,file1=file1.filename, file2=file2.filename)
    return render_template_string(HTML_TEMPLATE, differences=differences, show_iframe=show_iframe)

@app.route('/download')
def download_report():
    global report_buffer
    return send_file(report_buffer, as_attachment=True, download_name="pdf_comparison_report.pdf", mimetype='application/pdf')

if __name__ == '__main__':
    app.run(debug=True)